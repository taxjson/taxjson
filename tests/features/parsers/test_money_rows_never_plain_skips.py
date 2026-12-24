"""A row that carries money is booked or UNBOOKED, never a quiet skip
(backlog TJ-5614; the owner's rule: nothing silent that can give a wrong
figure).

- Questrade's dividend, fee, interest and reinvestment branches book the
  Net Amount: a row with a Net Amount of 0 (and, for a reinvestment, no
  units) and a Gross Amount or Commission that is not 0 was a quiet
  non-event. It is UNBOOKED now (`_money_cell`).
- The skip summary's line of unclassified rows was a `note:`, which stays
  in work/*.diag and the .sum: a plain skip was quieter on the console
  than a row the parser reports. It is an ATTENTION warning now, which
  `tjs run` echoes (`echo_parse_stats`); the recognized non-events'
  note stays in the files, a generic importer row mapped to `skip` among
  them (the mapping's own choice).
- Interactive Brokers: a Trades row of an asset category with no branch
  that has no Proceeds but units, a commission or another money cell was
  a plain skip. It is UNBOOKED now (one with Proceeds is refused, as
  before; so is an unknown section with money columns). An unknown
  section without money columns reaches the console through the skip
  summary, once per statement.
- The table: under each registered parser (`parsers.registry` SPECS,
  which the table's parser ids equal), a made-up row that carries money
  with its expected outcome, each beside a trade the same file books: it
  is UNBOOKED (a reported skip whose line, with the row's key, holds the
  case's words; never the template's own answer), or the parse refuses
  the file with the case's words (a `BrokerageParseError`: any other
  error, a fixture that no longer parses, fails the case), or it books
  (the control: backlog TJ-5669).
- Four Interactive Brokers shapes were plain skips, a count in the skip
  summary: a Fees row with no date, a Transfers row of an asset category
  with no branch that names a symbol, a tender row with proceeds on a
  positive quantity, a cash-takeover row with a positive quantity. Each
  is UNBOOKED with its key (backlog TJ-5667); so are a Corporate Actions
  row of cash on no quantity and a row of a type IB does not write that
  carries units or money.
- Webull read the currency before the action: a row of another action
  with a blank or a third currency was a non-event in the files,
  whatever it carried. The action is read first (backlog TJ-5670).
- The rule is the template's (backlog TJ-5668): a parser's skip or
  non-event of a row that carries money or shares (its `money_of`) is
  taken as UNBOOKED by `BaseBrokerage` unless the answer says why it may
  carry money (`Outcome.money_ok`), and the conformance kit reports the
  row (`money_findings`); a parser that skips rows and has no `money_of`
  is refused.
- `tjs run --strict` fails on the new UNBOOKED rows.

All data synthetic: accounts 99900099 and U1234567, made-up tickers
(SAMPLQ, ZZQB, ZZQT, ZZQM, ZZQ).
"""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import _hermetic  # (a synthetic HOME, offline: tests/_hermetic)
import _paths
from taxjson.lib.brokerages.base import (BaseBrokerage, BrokerageParseError, carried_text,
                                         count_unbooked, unbooked_line_key)
from taxjson.lib.brokerages.coinbase import CoinbaseBrokerage
from taxjson.lib.brokerages.generic import GenericBrokerage
from taxjson.lib.brokerages.ib_extractor import IbBrokerage
from taxjson.lib.brokerages.kraken import KrakenBrokerage
from taxjson.lib.brokerages.questrade import QuestradeBrokerage
from taxjson.lib.brokerages.rbc_direct import RbcBrokerage
from taxjson.lib.brokerages.webull import WebullBrokerage
from taxjson.lib.dispatch import python_module_argv
from taxjson.parsers import conformance, registry
from taxjson.parsers.protocol import Outcome, Row
from taxjson.pipeline import diagnostics
from _support.qt_parse import QH, qrow
from _support.ib_statement_rows import HEAD, TRADES_H, CA_H, XFER_H, _trade, _ca, _xfer
from _support.wb_rows import _H25, _BUY as _WB_BUY

_ACCT = "99900099"
_IB_ACCT = "U1234567"
_UNBOOKED = "warning: UNBOOKED:"
_ATTENTION = "warning: ATTENTION:"
_TZ = "TAXJSON_LOCAL_TZ"
_saved_tz = None


def setUpModule():
    # Crypto UTC stamps need a named zone outside a project.
    global _saved_tz
    _saved_tz = os.environ.get(_TZ)
    os.environ[_TZ] = "America/Toronto"


def tearDownModule():
    if _saved_tz is None:
        os.environ.pop(_TZ, None)
    else:
        os.environ[_TZ] = _saved_tz


def _parse_file(parser, files, which):
    """(parser, rows, stderr) of `parser` on `which` among `files`, each
    {name: text} in a folder of their own."""
    with tempfile.TemporaryDirectory() as td:
        for name, text in files.items():
            (Path(td) / name).write_text(text, encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            txs = parser.parse_file(Path(td) / which)
    return parser, txs, err.getvalue()


def _lines(err, prefix):
    return [ln for ln in err.splitlines() if ln.startswith(prefix)]


# ------------------------------------------------------------- Questrade
_QT_BUY = qrow(td="2025-01-15", action="Buy", sym="SAMPLQ", desc="SAMPLQ CORP",
               qty="100", price="10.00", gross="-1000.00", comm="-9.95", net="-1009.95",
               acct=_ACCT, act="Trades", atype="Individual")


def _qt_row(action, act, sym="", desc="SAMPLQ CORP", gross="0.00", comm="0.00",
            net="0.00", price="0.00", td="2025-04-01"):
    return qrow(td=td, action=action, sym=sym, desc=desc, qty="0", price=price,
                gross=gross, comm=comm, net=net, acct=_ACCT, act=act,
                atype="Individual")


# A dividend, a fee and an interest row whose Net Amount is 0 and whose
# Gross Amount or Commission is not: (row, label, the cell named).
_QT_ZERO_NET = {
    "dividend": (_qt_row("DIV", "Dividends", sym="SAMPLQ",
                         desc="SAMPLQ CORP CASH DIV ON 100 SHS", gross="40.00"),
                 "dividend row with money and a Net Amount of 0",
                 "carries 40.00 CAD (Gross Amount)"),
    "fee": (_qt_row("FCH", "Fees and rebates", desc="ADMIN FEE", comm="-2.50"),
            "fee row with money and a Net Amount of 0",
            "carries -2.50 CAD (Commission)"),
    "interest": (_qt_row("INT", "Interest", desc="CREDIT INTEREST", gross="3.10"),
                 "interest row with money and a Net Amount of 0",
                 "carries 3.10 CAD (Gross Amount)"),
    # A reinvestment with no units either (its branch tested the Quantity
    # and the Net Amount).
    "reinvestment": (_qt_row("REI", "Dividend reinvestment", sym="SAMPLQ",
                             desc="SAMPLQ CORP REINV", gross="-25.00"),
                     "reinvestment row with money and a Net Amount of 0",
                     "carries -25.00 CAD (Gross Amount)"),
}


def _qt(*rows):
    return _parse_file(QuestradeBrokerage(), {"export.csv": QH + "".join(rows)},
                       "export.csv")


class TestQuestradeZeroNetIncomeRows(unittest.TestCase):
    """The dividend, fee, interest and reinvestment branches tested the Net
    Amount (and a reinvestment's units): a Gross Amount or a Commission
    beside a Net Amount of 0 was a quiet non-event."""

    def test_other_money_beside_a_zero_net_is_unbooked(self):
        for kind, (row, label, cell) in _QT_ZERO_NET.items():
            with self.subTest(kind=kind):
                parser, txs, err = _qt(_QT_BUY, row)
                _known, reported, rest = parser.skip_classes()
                self.assertEqual((reported, rest), ({label: 1}, {}))
                self.assertEqual(len(txs), 1)       # the buy alone
                [line] = _lines(err, _UNBOOKED)
                self.assertIn(cell, line)
                self.assertIn(f"the {kind} branch books the Net Amount, which "
                              f"is 0 — NOT booked.", line)

    def test_a_few_cents_beside_a_zero_net_fee_is_unbooked(self):
        # A cent is money (`_money_cell` reads half a cent up): a fee row of
        # 3 cents of commission, or 4 of Gross Amount, beside a Net Amount
        # of 0 was a "zero-amount fee row" under a bound of 5 cents, with
        # no word (TJ-5767's run, questrade #356: a fee's non-event never
        # asks the template's money rule).
        for cells, cell in (({"comm": "-0.03"}, "carries -0.03 CAD (Commission)"),
                            ({"gross": "-0.04"}, "carries -0.04 CAD (Gross Amount)")):
            with self.subTest(cell=cell):
                parser, txs, err = _qt(_QT_BUY, _qt_row(
                    "FCH", "Fees and rebates", desc="ADMIN FEE", **cells))
                _known, reported, rest = parser.skip_classes()
                self.assertEqual((reported, rest), (
                    {"fee row with money and a Net Amount of 0": 1}, {}))
                self.assertEqual(len(txs), 1)       # the buy alone
                [line] = _lines(err, _UNBOOKED)
                self.assertIn(cell, line)

    def test_a_row_of_no_money_stays_a_quiet_non_event(self):
        # The informational distribution notice (a per-share rate in the
        # Price cell is no money), a zero fee, a zero interest row.
        rows = (_qt_row("DIV", "Dividends", sym="SAMPLQ", price="0.05",
                        desc="SAMPLQ CORP DIST ON 100 SHS REC 03/31/25"),
                _qt_row("FCH", "Fees and rebates", desc="ADMIN FEE"),
                _qt_row("INT", "Interest", desc="CREDIT INTEREST"),
                _qt_row("REI", "Dividend reinvestment", sym="SAMPLQ",
                        desc="SAMPLQ CORP REINV"))
        parser, _txs, err = _qt(_QT_BUY, *rows)
        known, reported, rest = parser.skip_classes()
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual(known, {"zero-net dividend row (informational)": 1,
                                 "zero-amount fee row": 1, "zero interest row": 1,
                                 "REI row with no shares and no cash": 1})
        self.assertEqual(_lines(err, _UNBOOKED) + _lines(err, _ATTENTION), [])

    def test_a_net_amount_still_books(self):
        # The Net Amount is what the branches book: a Gross beside it
        # changes nothing.
        parser, txs, err = _qt(_QT_BUY, _qt_row(
            "DIV", "Dividends", sym="SAMPLQ", desc="SAMPLQ CORP CASH DIV ON 100 SHS",
            gross="40.00", net="40.00"))
        self.assertEqual([t["action"] for t in txs], ["BUYSELL", "DIVIDEND"])
        self.assertEqual(parser.skip_classes()[1:], ({}, {}))
        self.assertNotIn("UNBOOKED", err)


# ---------------------------------------------------------- skip summary
class TestSkipSummaryReachesTheConsole(unittest.TestCase):
    """The unclassified rows' line is an ATTENTION warning, which the run
    echoes; the recognized non-events stay a note in the files."""

    def _echoed(self, err):
        """What `tjs run` shows of a parse's stderr (echo_parse_stats on
        it as the .diag)."""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "margin_questrade.json"
            out.write_text("{}", encoding="utf-8")
            out.with_name(out.name + ".diag").write_text(err, encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                diagnostics.echo_parse_stats(out)
        return buf.getvalue()

    def test_an_unclassified_skip_is_echoed(self):
        # An action no branch knows, moving nothing: still a skip, and
        # named on the console.
        parser, _txs, err = _qt(_QT_BUY, _qt_row("ZZQ", "Other", desc="SOMETHING NEW"))
        self.assertEqual(parser.skip_classes()[2], {"action ZZQ": 1})
        [line] = _lines(err, _ATTENTION)
        self.assertEqual(
            line, "warning: ATTENTION: export.csv: skipped 1 unclassified row(s) — "
            "action ZZQ: 1. If any of these are trades/income, book them in a .tt "
            "file: the parser needs a new branch (see CONTRIBUTING).")
        self.assertIn("skipped 1 unclassified row(s) — action ZZQ: 1.", self._echoed(err))

    def test_recognized_non_events_stay_in_the_files(self):
        _parser, _txs, err = _qt(_QT_BUY, _qt_row("FCH", "Fees and rebates",
                                                  desc="ADMIN FEE"))
        self.assertIn("note: export.csv: 1 recognized non-event row(s) not translated",
                      err)
        self.assertEqual(_lines(err, _ATTENTION), [])
        self.assertNotIn("non-event", self._echoed(err))

    def test_a_mapped_skip_stays_in_the_files(self):
        # The generic importer's `skip` target is the mapping's own choice
        # (docs/settings.md: "map it, or map it to skip"): a note in the
        # files, never the console's unclassified line; still a skip, not a
        # recognized non-event, so a file of such rows alone keeps its
        # "parsed to 0 transactions" warning (the review of TJ-5614).
        toml = _GENERIC_TOML.replace('"SELL" = "sell"\n', '"SELL" = "sell"\n"JNL" = "skip"\n')
        parser, _txs, err = _parse_file(
            GenericBrokerage(), {"generic_x.csv": _GENERIC_CSV
                                 + "2025-03-01,JNL,SAMPLQ,0,0,50.00,0,CAD\n",
                                 "generic_x.csv.toml": toml}, "generic_x.csv")
        known, reported, rest = parser.skip_classes()
        self.assertEqual((known, reported, rest), ({}, {}, {"action JNL (mapped skip)": 1}))
        self.assertEqual(_lines(err, _ATTENTION) + _lines(err, _UNBOOKED), [])
        self.assertIn("skipped 1 row(s) the mapping sends to skip — action JNL (mapped skip): 1",
                      err)

    def test_a_file_of_mapped_skips_alone_is_still_zero_transactions(self):
        from taxjson.bin.taxjson_brokerage import _only_nonevents
        toml = (_GENERIC_TOML.replace('"SELL" = "sell"\n', '"SELL" = "sell"\n"TRFIN" = "skip"\n'))
        head = _GENERIC_CSV.splitlines()[0]
        parser, txs, _err = _parse_file(
            GenericBrokerage(), {"generic_x.csv": head + "\n2025-03-01,TRFIN,SAMPLQ,100,0,0,0,CAD\n",
                                 "generic_x.csv.toml": toml}, "generic_x.csv")
        self.assertEqual(txs, [])
        self.assertEqual(_only_nonevents(parser), 0,
                         "not 'recognized non-events': the 0-transactions warning stands")

    def test_a_reported_row_is_not_listed_again(self):
        # Its UNBOOKED line names it; the summary adds no second line.
        row, _label, _cell = _QT_ZERO_NET["dividend"]
        _parser, _txs, err = _qt(_QT_BUY, row)
        self.assertEqual(len(_lines(err, _UNBOOKED)), 1)
        self.assertEqual(_lines(err, _ATTENTION), [])
        echoed = self._echoed(err)
        self.assertEqual(echoed.count("UNBOOKED"), 1, echoed)


# --------------------------------------------------- Interactive Brokers
def _ib(body, name="ib.csv"):
    return _parse_file(IbBrokerage(), {name: HEAD + body}, name)


def _ib_trade(sym, qty, proceeds, comm, cat):
    return _trade(sym, "2025-03-03, 10:00:00", qty, 1, proceeds, comm, cat=cat,
                  acct=_IB_ACCT)


_IB_BUY = _trade("SAMPLQ", "2025-03-02, 10:00:00", 10, 10, -100, -1, acct=_IB_ACCT)


class TestIbUnknownAssetCategory(unittest.TestCase):
    """A Trades row of a category the parser has no branch for (Bonds, a
    renamed category)."""

    def test_a_commission_and_no_proceeds_is_unbooked(self):
        parser, txs, err = _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 0, 0, -1.25, "Bonds"))
        _known, reported, rest = parser.skip_classes()
        self.assertEqual((reported, rest),
                         ({"Trades/Bonds (see UNBOOKED warning)": 1}, {}))
        self.assertEqual(len(txs), 1)
        [line] = _lines(err, _UNBOOKED)
        # The row's date and facts first, then why (TJ-5663).
        self.assertIn("] 2025-03-03 Trades row in asset category 'Bonds' (ZZQB) carries "
                      "Comm/Fee -1.25: this parser has no branch for that category — NOT "
                      "booked.", line)
        self.assertEqual(_lines(err, _ATTENTION + " ib.csv: skipped"), [])

    def test_units_and_no_money_is_unbooked(self):
        parser, _txs, err = _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 5, 0, 0, "Bonds"))
        self.assertEqual(parser.skip_classes()[2], {})
        self.assertIn("(ZZQB) moves 5 units: this parser has no branch",
                      "\n".join(_lines(err, _UNBOOKED)))

    def test_proceeds_are_still_refused(self):
        with self.assertRaises(BrokerageParseError) as cm:
            _ib(TRADES_H + _ib_trade("ZZQB", 1000, -1000, -1, "Bonds"))
        self.assertIn("asset category 'Bonds'", str(cm.exception))

    def test_a_row_of_nothing_is_a_skip_the_console_names(self):
        parser, _txs, err = _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 0, 0, 0, "Bonds"))
        self.assertEqual(parser.skip_classes()[2], {"Trades/Bonds": 1})
        self.assertEqual(_lines(err, _UNBOOKED), [])
        [line] = _lines(err, _ATTENTION + " ib.csv: skipped")
        self.assertIn("Trades/Bonds: 1", line)


class TestIbUnknownSection(unittest.TestCase):
    """A section with no branch that is not known metadata."""

    def test_money_columns_are_still_refused(self):
        with self.assertRaises(BrokerageParseError) as cm:
            _ib("Zzq Payments,Header,Currency,Date,Description,Amount\n"
                "Zzq Payments,Data,USD,2025-01-02,ZZQ PAYMENT,5\n")
        self.assertIn("'Zzq Payments' carries money columns", str(cm.exception))

    def test_no_money_columns_reaches_the_console_once(self):
        # Two rows of one section, a second section: one ATTENTION line
        # for the statement, which names both.
        parser, _txs, err = _ib(
            TRADES_H + _IB_BUY
            + "Zzq Notes,Header,Note\nZzq Notes,Data,one\nZzq Notes,Data,two\n"
            + "Zzq Other,Header,Note\nZzq Other,Data,three\n")
        self.assertEqual(parser.skip_classes()[2], {"section Zzq Notes (unknown)": 2,
                                                    "section Zzq Other (unknown)": 1})
        [line] = _lines(err, _ATTENTION + " ib.csv: skipped")
        self.assertIn("skipped 3 unclassified row(s) — section Zzq Notes (unknown): 2, "
                      "section Zzq Other (unknown): 1.", line)


class TestIbUnbookedCorporateActionsReported(unittest.TestCase):
    """An unhandled Corporate Actions row warned UNBOOKED is a reported
    skip: the skip summary, on the console now, does not repeat it."""

    def test_unhandled_row(self):
        parser, _txs, err = _ib(CA_H + _ca(
            "ZZQ(US0000000ZQ1) Name Change WITH US0000000ZQ2 1 for 1", -10))
        self.assertRegex(err, r"warning: UNBOOKED: \[row=ib\.csv:\d+:[0-9a-f]{16}\] 2025-03-02 "
                              r"-10 \('ZZQ\(US0000000ZQ1\) Name Change[^']*'\) for ZZQ: an "
                              r"unhandled Corporate Action row")
        _known, reported, rest = parser.skip_classes()
        self.assertEqual(rest, {})
        self.assertEqual(reported, {"Corporate Actions row not translated (see "
                                    "UNBOOKED warning)": 1})
        self.assertEqual(_lines(err, _ATTENTION + " ib.csv: skipped"), [])


# ---------------------------------------------------- the conformance table
_GENERIC_TOML = """\
[columns]
date = "Date"
action = "Type"
symbol = "Ticker"
quantity = "Qty"
price = "Price"
amount = "Amount"
fee = "Fee"
currency = "Currency"

[actions]
"BUY" = "buy"
"SELL" = "sell"

[defaults]
currency = "CAD"
"""
_GENERIC_CSV = ("Date,Type,Ticker,Qty,Price,Amount,Fee,Currency\n"
                "2025-01-15,BUY,SAMPLQ,10,10.00,-100.00,0,CAD\n")
_RBC_H = ('"Date","Activity","Symbol","Symbol Description","Quantity","Price",'
          '"Settlement Date","Value","Currency","Description"\n')
_RBC_H_AMOUNT = ('"Date","Activity","Symbol","Symbol Description","Quantity","Price",'
                 '"Settlement Date","Value","Amount","Currency","Description"\n')
_RBC_BUY = ('"January 15, 2025","Buy","SAMPLQ","SAMPLQ CORP","10","10.00",'
            '"January 17, 2025","-100.00","CAD","SAMPLQ - SAMPLQ CORP"\n')
_RBC_BUY_AMOUNT = ('"January 15, 2025","Buy","SAMPLQ","SAMPLQ CORP","10","10.00",'
                   '"January 17, 2025","-100.00","-100.00","CAD","SAMPLQ - SAMPLQ CORP"\n')
_CB_H = ("ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
         "Price at Transaction,Subtotal,Total (inclusive of fees and/or spread),"
         "Fees and/or Spread,Notes\n")
_CB_BUY = "cb1,2025-01-15 12:00:00 UTC,Buy,SOL,1,CAD,100,100,101,1,Bought SOL\n"
_KL_H = "txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"
_KT_H = "txid,ordertxid,pair,time,type,ordertype,price,cost,fee,vol,margin,misc,ledgers\n"
_KT_BUY = "T1,O1,XBT/USD,2025-02-10 14:25:18,buy,limit,40000,4000,8,0.1,,,\n"
_WB_PRE = (",,,,,,,,,\n"
           f"Account Number / Numéro de compte:,,,,,,,{_ACCT},,\n"
           "Year / Année:,,,,,,,2025,,\n"
           "Report / Rapport:,,,,,,,TRADING SUMMARY / RÉSUMÉ DES TRANSACTIONS,,\n")


def _generic(csv_text):
    return _parse_file(GenericBrokerage(), {"generic_x.csv": csv_text,
                                            "generic_x.csv.toml": _GENERIC_TOML},
                       "generic_x.csv")


def _kraken(name, text):
    parser = KrakenBrokerage()
    parser.stablecoins_as_cash = True
    return _parse_file(parser, {name: text}, name)


def _rbc(header, row, buy):
    return _parse_file(RbcBrokerage(), {"rbc.csv": header + row + buy}, "rbc.csv")


def _coinbase(row):
    return _parse_file(CoinbaseBrokerage(), {"cb_2025.csv": _CB_H + _CB_BUY + row},
                       "cb_2025.csv")


def _webull(row):
    return _parse_file(WebullBrokerage(), {"wb.csv": _WB_PRE + _H25 + _WB_BUY + row},
                       "wb.csv")


_FEES_H = "Fees,Header,Subtitle,Currency,Date,Description,Amount\n"
_IB_FEE_NO_DATE = "Fees,Data,Other Fees,USD,,Snapshot Quote Fee,-10.00\n"
_IB_FEE_DATED = "Fees,Data,Other Fees,USD,2025-02-03,Market Data Fee for Jan 2025,-10\n"
_IB_TENDER_CASH_IN = _ca(
    "ZZQT.TEN(99900099) Merged(Voluntary Offer Allocation) WITH US0000000ZQ3 1 for 1 "
    "(ZZQT, ZZQT CORP, US0000000ZQ3)", 400, proceeds=5250)
_IB_TAKEOVER = ("ZZQM(US0000000ZQ4) Merged(Acquisition) FOR USD 12.00 PER SHARE "
                "(ZZQM, ZZQM CORP, US0000000ZQ4)")
_IB_CASH_ON_NOTHING = _ca("ZZQC(US0000000ZQ5) Cash Distribution (ZZQC, ZZQC CORP, "
                          "US0000000ZQ5)", 0, proceeds=33.5)
_RBC_NEW = ('"March 15, 2025","Fancy New Thing","SAMPLQ","SAMPLQ CORP","","",'
            '"March 15, 2025","12.00","CAD","SAMPLQ - SOMETHING NEW"\n')
_RBC_NEW_AMOUNT = ('"March 15, 2025","Fancy New Thing","SAMPLQ","SAMPLQ CORP","","",'
                   '"March 15, 2025","12.00","0.00","CAD","SAMPLQ - SOMETHING NEW"\n')
_WB_DIV = ',SAMPLQ,SAMPLQ CORP,SHS,,,,"125.00"\n'

# What a case expects of its money row.
UNBOOKED, REFUSED, BOOKED = "UNBOOKED", "refused", "booked"

# (parser id (parsers.registry), case, a parse of the file -> (parser, rows,
# stderr), the outcome, its words): a made-up row that carries money,
# beside one row the file books (so a fixture the parser no longer reads
# fails its case). UNBOOKED: the words are in the row's UNBOOKED line;
# REFUSED: in the BrokerageParseError; BOOKED: the actions the file books.
_TABLE = (
    ("questrade", "an unknown action with a Gross Amount",
     lambda: _qt(_QT_BUY, _qt_row("ZZQ", "Other", gross="40.00")),
     UNBOOKED, "action 'ZZQ' carries 40.00 CAD (Gross Amount)"),
    ("questrade", "an unknown action with a Commission",
     lambda: _qt(_QT_BUY, _qt_row("ZZQ", "Other", comm="-2.50")),
     UNBOOKED, "action 'ZZQ' carries -2.50 CAD (Commission)"),
    ("questrade", "a dividend with a zero net",
     lambda: _qt(_QT_BUY, _QT_ZERO_NET["dividend"][0]),
     UNBOOKED, "carries 40.00 CAD (Gross Amount)"),
    ("questrade", "a dividend with a net (the control)",
     lambda: _qt(_QT_BUY, _qt_row("DIV", "Dividends", sym="SAMPLQ", gross="40.00",
                                  net="40.00", desc="SAMPLQ CORP CASH DIV ON 100 SHS")),
     BOOKED, ("BUYSELL", "DIVIDEND")),
    ("ib", "Trades of an unknown category with a commission",
     lambda: _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 0, 0, -1.25, "Bonds")),
     UNBOOKED, "Trades row in asset category 'Bonds' (ZZQB) carries Comm/Fee -1.25"),
    ("ib", "Trades of an unknown category with Proceeds",
     lambda: _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 1000, -1000, -1, "Bonds")),
     REFUSED, "Trades row in asset category 'Bonds' (ZZQB) moves money"),
    ("ib", "an unknown section with money columns",
     lambda: _ib(TRADES_H + _IB_BUY + "Zzq Payments,Header,Currency,Date,Description,Amount\n"
                 "Zzq Payments,Data,USD,2025-01-02,ZZQ PAYMENT,5\n"),
     REFUSED, "unknown IB section 'Zzq Payments' carries money columns (Amount)"),
    # The four shapes of TJ-5667.
    ("ib", "a Fees row with no date",
     lambda: _ib(TRADES_H + _IB_BUY + _FEES_H + _IB_FEE_NO_DATE),
     UNBOOKED, "Fees row 'Snapshot Quote Fee' carries Amount -10.00 USD and has no date"),
    ("ib", "a Transfers row of an unknown asset category with a symbol",
     lambda: _ib(TRADES_H + _IB_BUY + XFER_H + _xfer("ZZQB", "2025-03-04", 5, 5000,
                                                      cat="Bonds")),
     UNBOOKED, "2025-03-04 Transfers row in asset category 'Bonds' (ZZQB, ACATS) moves "
               "5 units (Qty)"),
    ("ib", "a tender row with proceeds on a positive quantity",
     lambda: _ib(TRADES_H + _IB_BUY + CA_H + _IB_TENDER_CASH_IN),
     UNBOOKED, "2025-03-02 tender/voluntary offer for ZZQT.US: a row of quantity 400 "
               "carries Proceeds 5250.00 USD"),
    ("ib", "a cash-takeover row with a positive quantity",
     lambda: _ib(TRADES_H + _IB_BUY + CA_H + _ca(_IB_TAKEOVER, 10, proceeds=-120)),
     UNBOOKED, "2025-03-02 ZZQM cash takeover: a row of quantity 10 (Proceeds -120.00 USD"),
    # Found with the template's rule (TJ-5668).
    ("ib", "a Corporate Actions row of cash on no quantity",
     lambda: _ib(TRADES_H + _IB_BUY + CA_H + _IB_CASH_ON_NOTHING),
     UNBOOKED, "carries Proceeds 33.50 USD on no quantity"),
    ("ib", "a trade under a row type IB does not write",
     lambda: _ib(TRADES_H + _IB_BUY + _ib_trade("ZZQB", 5, -50, -1, "Stocks").replace(
         "Trades,Data,", "Trades,data,")),
     UNBOOKED, "2025-03-03 Trades row ZZQB moves 5 units (Quantity): its row type is 'data'"),
    ("ib", "a dated fee (the control)",
     lambda: _ib(TRADES_H + _IB_BUY + _FEES_H + _IB_FEE_DATED),
     BOOKED, ("BUYSELL", "FEE")),
    ("rbc_direct", "an unknown activity with a Value",
     lambda: _rbc(_RBC_H, _RBC_NEW, _RBC_BUY),
     UNBOOKED, "an UNCLASSIFIED row that moves cash"),
    ("rbc_direct", "a Value beside an Amount of 0",
     lambda: _rbc(_RBC_H_AMOUNT, _RBC_NEW_AMOUNT, _RBC_BUY_AMOUNT),
     UNBOOKED, "an UNCLASSIFIED row that moves cash"),
    ("generic", "an unmapped action with an Amount",
     lambda: _generic(_GENERIC_CSV + "2025-03-01,ZZQ,SAMPLQ,0,0,50.00,0,CAD\n"),
     UNBOOKED, "2025-03-01 SAMPLQ quantity 0 amount 50.00 action 'ZZQ'"),
    ("generic", "an unmapped action with a Fee",
     lambda: _generic(_GENERIC_CSV + "2025-03-01,ZZQ,,0,0,0,2.50,CAD\n"),
     UNBOOKED, "action 'ZZQ' (not in [actions], no [[classify]] rule) carries a "
               "quantity/amount/fee"),
    ("coinbase", "an unknown type with a quantity",
     lambda: _coinbase("cb2,2025-03-01 12:00:00 UTC,Zzq Payout,SOL,1,CAD,100,,,,\n"),
     UNBOOKED, "2025-03-01 Zzq Payout 1 SOL"),
    ("coinbase", "an unknown type with a Total and no quantity",
     lambda: _coinbase("cb2,2025-03-01 12:00:00 UTC,Zzq Payout,CAD,0,CAD,,,5.00,,\n"),
     UNBOOKED, "2025-03-01 Zzq Payout 5 CAD"),
    ("kraken", "a ledgers row of an unknown type",
     lambda: _kraken("kr_ledgers.csv", _KL_H + (
         "L0,R0,2025-02-01 12:00:00,deposit,,currency,SOL,spot,2,0,2\n"
         "L1,R1,2025-03-01 12:00:00,zzq,,currency,SOL,spot,1.5,0,3.5\n")),
     UNBOOKED, "2025-03-01 zzq 1.5 SOL"),
    ("kraken", "a trades row of an unknown type",
     lambda: _kraken("kr_trades.csv", _KT_H + _KT_BUY + (
         "T2,O2,XBT/USD,2025-02-11 10:00:00,zzq,limit,40000,4000,8,0.1,,,\n")),
     UNBOOKED, "2025-02-11 10:00:00 XBT/USD 0.1"),
    ("webull", "an unknown action in USD",
     lambda: _webull("USD,03-03-2025,ZZQ" + _WB_DIV),
     UNBOOKED, "03-03-2025 ZZQ SAMPLQ (amount 125.00)"),
    # The currency read before the action (TJ-5670).
    ("webull", "an unknown action with a blank currency",
     lambda: _webull(",03-03-2025,DIV" + _WB_DIV),
     UNBOOKED, "03-03-2025 DIV SAMPLQ (amount 125.00)"),
    ("webull", "an unknown action in a third currency",
     lambda: _webull("EUR,03-03-2025,DIV" + _WB_DIV),
     UNBOOKED, "03-03-2025 DIV SAMPLQ (amount 125.00)"),
    ("webull", "a blank action with a blank currency and an amount",
     lambda: _webull(",03-03-2025," + _WB_DIV),
     REFUSED, "a row with a blank Action Code carries trade cells"),
    ("webull", "a trade in a third currency",
     lambda: _webull('EUR,03-03-2025,BUY,SAMPLQ,SAMPLQ CORP,SHS,10,10.00,,"(100.00)"\n'),
     REFUSED, "BUY row has currency 'EUR'"),
)


class TestMoneyRowsByParser(unittest.TestCase):
    """The table: each made-up money row meets the outcome its case
    states, under every registered parser."""

    def test_the_table_covers_every_registered_parser(self):
        self.assertEqual({pid for pid, *_ in _TABLE}, {s.id for s in registry.SPECS})
        for pid in {pid for pid, *_ in _TABLE}:
            with self.subTest(parser=pid):
                # Each parser has a row that is UNBOOKED: the rule's own case.
                self.assertIn(UNBOOKED, [o for p, _c, _f, o, _w in _TABLE if p == pid])

    def test_each_case_names_its_parser(self):
        for pid, case, parse, expected, _words in _TABLE:
            if expected == REFUSED:
                continue
            with self.subTest(parser=pid, case=case):
                parser, _txs, _err = parse()
                self.assertIs(type(parser), registry.parser_class(pid))

    def test_each_case(self):
        for pid, case, parse, expected, words in _TABLE:
            with self.subTest(parser=pid, case=case):
                if expected == REFUSED:
                    # A refusal is the parser's own, in the case's words:
                    # another error (a fixture that no longer parses, a
                    # ValueError of a cell) fails the case.
                    with self.assertRaises(BrokerageParseError) as cm:
                        parse()
                    self.assertIn(words, str(cm.exception))
                    continue
                parser, txs, err = parse()
                _known, reported, rest = parser.skip_classes()
                self.assertEqual(rest, {}, "a plain skip")
                self.assertEqual(parser.money_fallbacks, [],
                                 "the parser's own branch answers, not the template")
                lines = _lines(err, _UNBOOKED)
                if expected == BOOKED:
                    self.assertEqual(tuple(t["action"] for t in txs), words)
                    self.assertEqual((reported, lines), ({}, []))
                    continue
                self.assertEqual(expected, UNBOOKED)
                # The file's other row books (the fixture parses), and the
                # money row is one reported skip with one keyed UNBOOKED line.
                self.assertEqual(len(txs), 1, err)
                self.assertEqual(sum(reported.values()), 1, reported)
                [line] = lines
                self.assertIn(words, line)
                self.assertIsNotNone(unbooked_line_key(line), line)
                self.assertEqual(count_unbooked(err.splitlines()), 1)


class TestIbShapesThatWerePlainSkips(unittest.TestCase):
    """Backlog TJ-5667: the four shapes, each UNBOOKED under its label,
    and what stays quiet beside them (a row that moves nothing)."""

    def _one(self, body):
        parser, txs, err = _ib(TRADES_H + _IB_BUY + body)
        return parser.skip_classes(), txs, err

    def test_a_dateless_fee(self):
        (_k, reported, rest), txs, err = self._one(_FEES_H + _IB_FEE_NO_DATE + _IB_FEE_DATED)
        self.assertEqual((reported, rest),
                         ({"Fees row with no date (see UNBOOKED warning)": 1}, {}))
        self.assertEqual([t["action"] for t in txs], ["BUYSELL", "FEE"])
        self.assertRegex(err, r"warning: UNBOOKED: \[row=ib\.csv:7:[0-9a-f]{16}\] Fees row "
                              r"'Snapshot Quote Fee' carries Amount -10\.00 USD and has no "
                              r"date and no 'for Mmm YYYY' in its description: the fee has "
                              r"no tax year — NOT booked\.")
        self.assertIn("note: book by hand (ib.csv): book a Fees row that has no date as a "
                      ".tt FEE line", err)
        # The bare total of the skipped fees is gone: the row's line says it.
        self.assertNotIn("IB Fees row(s)", err)

    def test_a_fee_dated_by_its_description_still_books(self):
        (_k, reported, rest), txs, _err = self._one(
            _FEES_H + "Fees,Data,Other Fees,USD,,Market Data Fee for Feb 2025,-10\n")
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual([(t["action"], t["date"]) for t in txs],
                         [("BUYSELL", "2025-03-02"), ("FEE", "2025-02-01")])

    def test_a_dateless_fee_of_nothing_stays_a_skip(self):
        (_k, reported, rest), _txs, err = self._one(
            _FEES_H + "Fees,Data,Other Fees,USD,,Snapshot Quote Fee,0\n")
        self.assertEqual((reported, rest),
                         ({}, {"Fees row with no date and an Amount of 0": 1}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_transfer_of_an_unknown_asset_category(self):
        (_k, reported, rest), _txs, err = self._one(
            XFER_H + _xfer("ZZQB", "2025-03-04", 5, 5000, cat="Bonds"))
        self.assertEqual((reported, rest),
                         ({"Transfers/Bonds (see UNBOOKED warning)": 1}, {}))
        self.assertIn("this parser has no branch for that category — NOT booked.", err)

    def test_a_transfer_with_a_value_and_no_quantity(self):
        (_k, reported, _rest), _txs, err = self._one(
            XFER_H + _xfer("ZZQB", "2025-03-04", 0, 5000, cat="Bonds"))
        self.assertEqual(reported, {"Transfers/Bonds (see UNBOOKED warning)": 1})
        self.assertIn("(ZZQB, ACATS) carries 5000 (Market Value)", err)

    def test_a_transfer_that_moves_nothing_and_a_cash_row(self):
        # No units and no value: a skip, as before. A cash row (no symbol)
        # is custody of money: the recognized non-event it was.
        (known, reported, rest), _txs, err = self._one(
            XFER_H + _xfer("ZZQB", "2025-03-04", 0, 0, cat="Bonds")
            + _xfer("", "2025-03-05", 0, 250, cat="Bonds"))
        self.assertEqual((reported, rest), ({}, {"Transfers/Bonds": 1}))
        self.assertEqual(known.get("Transfers cash row"), 1)
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_tender_with_proceeds_on_a_positive_quantity(self):
        (_k, reported, rest), _txs, err = self._one(CA_H + _IB_TENDER_CASH_IN)
        self.assertEqual((reported, rest), (
            {"Corporate Actions row not booked (see UNBOOKED warning)": 1}, {}))
        self.assertEqual(len(_lines(err, _UNBOOKED)), 1)
        self.assertIn("the parser books a tender's cash on the shares given up (a "
                      "negative quantity) alone — NOT booked.", err)
        # The tender's own note no longer calls the journal a no-op.
        self.assertNotIn("recognized no-op", err)

    def test_a_tender_journal_of_no_proceeds_stays_a_non_event(self):
        (known, reported, rest), _txs, err = self._one(CA_H + _ca(
            "ZZQT.TEN(99900099) Merged(Voluntary Offer Allocation) WITH US0000000ZQ3 1 "
            "for 1 (ZZQT, ZZQT CORP, US0000000ZQ3)", 400))
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual(known.get("Corporate Actions tender/voluntary-offer share "
                                   "journal (zero proceeds)"), 1)
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_cash_takeover_with_a_positive_quantity(self):
        (_k, reported, rest), txs, err = self._one(
            CA_H + _ca(_IB_TAKEOVER, 10, proceeds=-120))
        self.assertEqual((reported, rest), (
            {"Corporate Actions row not booked (see UNBOOKED warning)": 1}, {}))
        self.assertEqual(len(txs), 1)
        self.assertIn("the parser books a takeover's cash on the shares given up (a "
                      "negative quantity) alone — NOT booked.", err)

    def test_a_cash_takeover_of_shares_given_up_still_books(self):
        (_k, reported, rest), txs, err = self._one(
            CA_H + _ca(_IB_TAKEOVER, -10, proceeds=120))
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual([(t["action"], t["symbol"], t["quantity"], t["net_amount"])
                          for t in txs[1:]], [("BUYSELL", "ZZQM.US", -10.0, 120.0)])
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_cash_takeover_row_of_nothing_stays_a_skip(self):
        (_k, reported, rest), _txs, err = self._one(CA_H + _ca(_IB_TAKEOVER, 0))
        self.assertEqual((reported, rest), (
            {}, {"Corporate Actions cash-takeover row with a positive quantity": 1}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_cancellation_takes_an_unbooked_row_back(self):
        # A `Ca` row of the same description and the negated quantity
        # undoes the row: its UNBOOKED line and its count go with it.
        (_k, reported, rest), _txs, err = self._one(
            CA_H + _ca(_IB_TAKEOVER, 10, proceeds=-120)
            + _ca(_IB_TAKEOVER, -10, proceeds=120, code="Ca"))
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])


class TestWebullReadsTheActionFirst(unittest.TestCase):
    """Backlog TJ-5670: the action, then the currency."""

    def test_a_money_row_is_unbooked_whatever_its_currency(self):
        for currency in ("USD", "CAD", "", "EUR"):
            with self.subTest(currency=currency):
                parser, txs, err = _webull(f"{currency},03-03-2025,DIV" + _WB_DIV)
                self.assertEqual(parser.skip_classes(), ({}, {"action DIV": 1}, {}))
                self.assertEqual(len(txs), 1)
                [line] = _lines(err, _UNBOOKED)
                self.assertIn("03-03-2025 DIV SAMPLQ (amount 125.00): a Webull row of an "
                              "action code the parser does not book — NOT booked.", line)

    def test_a_row_of_another_action_and_no_money_is_reported_in_the_files(self):
        # As a USD row of the kind is: the parser's warning names the code.
        parser, _txs, err = _webull("EUR,03-03-2025,ZZQ,SAMPLQ,SAMPLQ CORP,SHS,,,,\n")
        self.assertEqual(parser.skip_classes(), ({}, {"action ZZQ": 1}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])
        self.assertIn("skipped 1 row(s) with other action codes (1× ZZQ)", err)

    def test_the_header_and_the_preamble_repeated_stay_non_events(self):
        # A second page: the preamble's lines (a label in the currency
        # cell; the account number and the year sit under trade columns)
        # and the header's labels.
        parser, txs, err = _webull(
            _WB_PRE + _H25 + 'CAD,13-12-2024,BUY,SHOP,SHOPIFY INC,SHS,10,95.00,,"(954.95)"\n')
        known, reported, rest = parser.skip_classes()
        self.assertEqual((reported, rest), ({}, {}))
        self.assertEqual(known, {"repeated page header or preamble row": 4})
        self.assertEqual(len(txs), 2)
        self.assertEqual(parser.money_fallbacks, [])
        self.assertEqual(_lines(err, _UNBOOKED), [])


# ------------------------------------- each reason only where it is true
def _fallback(parser):
    """(kind, label) of the one row the template took as UNBOOKED."""
    [(_line, kind, label, _carried)] = parser.money_fallbacks
    return kind, label


class TestAReasonHoldsOnlyWhereItIsTrue(unittest.TestCase):
    """The review of TJ-5668: a `money_ok` reason granted on a test weaker
    than the reason certified rows that were silent before. Each branch
    gives its reason only to the rows the reason is true of; any other row
    that carries money or units has none, and is UNBOOKED (the template's
    line, with the row's key). The row of no money stays what it was."""

    def _unbooked_by_the_template(self, parsed, label, words):
        parser, txs, err = parsed
        self.assertEqual(_fallback(parser)[1], label)
        self.assertEqual(parser.skip_classes()[1:],
                         ({f"{label} (see UNBOOKED warning)": 1}, {}))
        [line] = _lines(err, _UNBOOKED)
        self.assertIn(words, line)
        self.assertIsNotNone(unbooked_line_key(line))
        return txs

    # -- Webull: a label line is told by its cells, never by its currency
    def test_webull_a_currency_cell_that_is_no_code_decides_nothing(self):
        for currency in ("EURO", "US$", "CAD$", "Total / Total:"):
            with self.subTest(currency=currency):
                parser, _txs, err = _webull(f"{currency},03-03-2025,DIV" + _WB_DIV)
                self.assertEqual(parser.skip_classes(), ({}, {"action DIV": 1}, {}))
                self.assertIn("03-03-2025 DIV SAMPLQ (amount 125.00)",
                              "".join(_lines(err, _UNBOOKED)))

    def test_webull_an_action_code_with_money_and_no_date_or_symbol(self):
        parser, _txs, err = _webull(',,DIV,,,,,,,"125.00"\n')
        self.assertEqual(parser.skip_classes(), ({}, {"action DIV": 1}, {}))
        self.assertEqual(len(_lines(err, _UNBOOKED)), 1)

    def test_webull_footer_total_and_page_lines_stay_non_events(self):
        # No date and no symbol: a line of the statement, whatever sits
        # under the price or proceeds column (a year, a total).
        for line in ("Fin,,,,,,,2025,,\n", ',,,,TOTAL,,,,,"(2,854.95)"\n',
                     ",,Page 2,,,,,,,\n", ",,,,CLASS A SHS,,,,,\n",
                     'Total / Total:,,,,,,,,,"(2,854.95)"\n'):
            with self.subTest(line=line):
                parser, txs, err = _webull(line)
                self.assertEqual(parser.skip_classes(),
                                 ({"repeated page header or preamble row": 1}, {}, {}))
                self.assertEqual((len(txs), parser.money_fallbacks), (1, []))
                self.assertEqual(_lines(err, "warning:"), [])

    def test_webull_the_refusal_names_the_cells_that_made_it(self):
        with self.assertRaises(BrokerageParseError) as cm:
            _webull(",,,SAMPLQ,SAMPLQ CORP,SHS,,95.00,,\n")
        self.assertIn("a row with a blank Action Code carries trade cells (price 95.00) — "
                      "refusing", str(cm.exception))
        with self.assertRaises(BrokerageParseError) as cm:
            _webull("," + "03-03-2025," + _WB_DIV)
        self.assertIn("trade cells (date 03-03-2025, proceeds 125.00)", str(cm.exception))

    # -- IB: a subtotal says Total, or has no date and no symbol
    def test_ib_a_blank_cell_alone_makes_no_subtotal(self):
        comm_h = "Commission Adjustments,Header,Currency,Date,Description,Amount\n"
        for case, body, label, words in (
                ("Trades, blank Asset Category",
                 'Trades,Data,Order,,USD,U1234567,ZZQB,"2025-03-03, 10:00:00",5,10,0,-50,-1,'
                 '0,0,0,O\n',
                 "Trades subtotal row", "2025-03-03 Trades row ZZQB moves 5 units (Quantity)"),
                ("Transfers, blank category",
                 XFER_H + _xfer("ZZQB", "2025-03-04", 5, 5000, cat=""),
                 "Transfers subtotal row", "2025-03-04 Transfers row ZZQB moves 5 units (Qty)"),
                ("Fees, blank Currency",
                 _FEES_H + "Fees,Data,Other Fees,,2025-02-03,Market Data Fee,-10\n",
                 "Fees subtotal row", "2025-02-03 Fees row carries -10 (Amount)"),
                ("cash takeover, blank Currency",
                 CA_H + _ca(_IB_TAKEOVER, -10, proceeds=120, cur=""),
                 "Corporate Actions subtotal row",
                 "2025-03-02 Corporate Actions row moves -10 units (Quantity)"),
                ("Commission Adjustments, blank Currency",
                 comm_h + "Commission Adjustments,Data,,2025-02-03,Commission refund ZZQ,4.00\n",
                 "Commission Adjustments subtotal row",
                 "2025-02-03 Commission Adjustments row carries 4.00 (Amount)")):
            with self.subTest(case=case):
                txs = self._unbooked_by_the_template(_ib(TRADES_H + _IB_BUY + body),
                                                     label, words)
                self.assertEqual(len(txs), 1)

    def test_ib_a_subtotal_stays_a_non_event(self):
        # It says Total, or it has no date and no symbol.
        parser, txs, err = _ib(
            TRADES_H + _IB_BUY
            + 'Trades,Data,SubTotal,,Stocks,USD,,SAMPLQ,,10,,,-100,-1,0,0,0,\n'.replace(
                "SubTotal,,", "SubTotal,")
            + _FEES_H + _IB_FEE_DATED + "Fees,Data,Total,,,,-10\n"
            + "Fees,Data,Other Fees,,,,-10\n"
            + XFER_H + "Transfers,Data,Total,,,,,,,,,,5000,,,\n"
            + CA_H + "Corporate Actions,Data,Total,,,,,0,120,0,0,\n"
            + "Corporate Actions,Data,,,,,,0,120,0,0,\n")
        known, reported, rest = parser.skip_classes()
        self.assertEqual((reported, rest, parser.money_fallbacks), ({}, {}, []))
        self.assertEqual({k: n for k, n in known.items() if "metadata" not in k},
                         {"Trades roll-up row (SubTotal)": 1, "Fees subtotal row": 2,
                          "Transfers subtotal row": 1, "Corporate Actions subtotal row": 2})
        self.assertEqual(_lines(err, _UNBOOKED), [])
        self.assertEqual([t["action"] for t in txs], ["BUYSELL", "FEE"])

    def test_ib_a_cash_transfer_moves_no_units(self):
        txs = self._unbooked_by_the_template(
            _ib(TRADES_H + _IB_BUY + XFER_H + _xfer("", "2025-03-04", 5, 5000, cat="Bonds")),
            "Transfers cash row", "2025-03-04 Transfers row moves 5 units (Qty)")
        self.assertEqual(len(txs), 1)
        # No units: the cash row it was (a value alone is custody of money).
        parser, _txs, err = _ib(TRADES_H + _IB_BUY + XFER_H
                                + _xfer("", "2025-03-05", 0, 250, cat="Cash"))
        self.assertEqual(parser.skip_classes()[0].get("Transfers cash row"), 1)
        self.assertEqual((parser.money_fallbacks, _lines(err, _UNBOOKED)), ([], []))

    # -- IB: rows no header names, and a cancellation of nothing
    def test_ib_a_data_row_with_no_header_row(self):
        txs = self._unbooked_by_the_template(
            _ib(TRADES_H + _IB_BUY + "Zzq Pay,Data,USD,2025-01-02,ZZQ PAYMENT,5\n"),
            "section Zzq Pay: Data row with no Header row",
            "Zzq Pay row with no Header row holds 5 (cell 6)")
        self.assertEqual(len(txs), 1)
        # No number in it: the skip it was (a date and an id are none).
        parser, _txs, err = _ib(TRADES_H + _IB_BUY
                                + "Zzq Pay,Data,USD,2025-01-02,ZZQ NOTE,U1234567,0\n")
        self.assertEqual(parser.skip_classes()[1:],
                         ({}, {"section Zzq Pay: Data row with no Header row": 1}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_ib_a_retyped_header_and_data_pair(self):
        parser, _txs, err = _ib(
            TRADES_H + _IB_BUY + "Dividends,header,Currency,Date,Description,Amount\n"
            "Dividends,data,USD,2025-01-02,ZZQ(US0000000ZQ1) Cash Dividend USD 0.5 per "
            "Share (Ordinary Dividend),5\n")
        self.assertEqual(parser.skip_classes()[1:], (
            {"row of unknown type 'data' (see UNBOOKED warning)": 1},
            {"row of unknown type 'header'": 1}))
        [line] = _lines(err, _UNBOOKED)
        self.assertIn("Dividends row with no Header row holds 5 (cell 6): its row type is "
                      "'data'", line)

    def test_ib_a_cancellation_whose_original_is_in_no_statement(self):
        parser, txs, err = _ib(TRADES_H + _IB_BUY + CA_H
                               + _ca(_IB_TAKEOVER, 10, proceeds=-120, code="Ca"))
        self.assertEqual(len(txs), 1)
        self.assertEqual(parser.skip_classes()[1:], (
            {"Corporate Actions Ca row whose original is not in this statement (see "
             "warning)": 1}, {}))
        [line] = _lines(err, _UNBOOKED)
        self.assertRegex(line, r"^warning: UNBOOKED: \[row=ib\.csv:7:[0-9a-f]{16}\] 2025-03-02 "
                               r"ib\.csv line 7 \(Corporate Actions\): IB cancelled \(Ca\) the "
                               r"corporate action '.*' \(10\) but its original row is not in "
                               r"this account's statements — nothing undone, NOT booked")
        self.assertEqual(_lines(err, _ATTENTION + " ib.csv: skipped"), [])

    # -- IB: the tender's note and the takeover's cell
    def test_ib_a_cancelled_tender_row_gives_the_note_back(self):
        # A round trip: the shares to the placeholder and back.
        to = "Tendered to 99900099 1 FOR 1 (ZZQT.TEN, ZZQT CORP - TENDER, US0000000ZQ3)"
        alloc = "Merged(Voluntary Offer Allocation) WITH US0000000ZQ3 1 for 1"
        journal = (_ca(f"ZZQT(US0000000ZQ3) {to}", -400)
                   + _ca(f"ZZQT.TEN(US0000000ZQ3) {to}", 400)
                   + _ca(f"ZZQT.TEN(99900099) {alloc} (ZZQT.TEN, ZZQT CORP - TENDER, "
                         f"US0000000ZQ3)", -400))
        tender = f"ZZQT.TEN(99900099) {alloc} (ZZQT, ZZQT CORP, US0000000ZQ3)"
        back = _ca(tender, 400)
        cash_in = _ca(tender, 400, proceeds=5250, when="2025-03-03, 20:25:00")
        undo = _ca(tender, -400, proceeds=-5250, when="2025-03-03, 20:25:00", code="Ca")
        _p, _t, err = _ib(TRADES_H + _IB_BUY + CA_H + journal + back + cash_in)
        self.assertNotIn("recognized no-op", err)
        self.assertEqual(len(_lines(err, _UNBOOKED)), 1)
        _p, _t, err = _ib(TRADES_H + _IB_BUY + CA_H + journal + back + cash_in + undo)
        self.assertEqual(_lines(err, _UNBOOKED), [])
        self.assertIn("with no cash — recognized no-op, nothing booked.", err)

    def test_ib_a_takeover_row_of_a_value_on_no_quantity_names_the_value(self):
        _p, _t, err = _ib(TRADES_H + _IB_BUY + CA_H + _ca(_IB_TAKEOVER, 0, value=50))
        [line] = _lines(err, _UNBOOKED)
        self.assertIn("carries Value 50.00 USD on no quantity", line)
        self.assertNotIn("Proceeds 0.00", line)

    # -- RBC: a mark-to-market journal is not certified, and not counted
    def test_rbc_a_mark_to_market_journal_is_named_on_the_console(self):
        mkt = ('"March 12, 2025","Other","","","","","March 12, 2025","{v}","USD",'
               '"MKT - MARK TO MARKET"\n')
        parser, txs, err = _rbc(_RBC_H, mkt.format(v="425.30"), _RBC_BUY)
        self.assertEqual(parser.skip_classes(), ({"mark-to-market cash journal": 1}, {}, {}))
        self.assertEqual((len(txs), parser.money_fallbacks), (1, []))
        [line] = _lines(err, _ATTENTION)
        self.assertIn("rbc.csv: line 2: March 12, 2025 Other - qty=0 value=425.3 USD 'MKT - "
                      "MARK TO MARKET': a mark-to-market cash journal is in neither the "
                      "books nor the account's cash events", line)
        # Visible, and not an UNBOOKED row: `run --strict` does not count it.
        # It is a lint finding, as every ATTENTION warning of the parser is.
        self.assertEqual(count_unbooked(err.splitlines()), 0)
        self.assertEqual(len(parser.lint_findings), 1)
        parser, _txs, err = _rbc(_RBC_H, mkt.format(v="0.00"), _RBC_BUY)
        self.assertEqual(parser.skip_classes()[0], {"mark-to-market cash journal": 1})
        self.assertEqual(_lines(err, _ATTENTION), [])

    def test_rbc_a_mark_to_market_journal_of_a_value_beside_an_amount_of_0_is_named(self):
        # TJ-5625 (the mutation run of rbc_direct, #493): in an export with
        # the Amount column too, a journal's money can sit in its Value cell
        # beside an Amount of 0 (TJ-5614). `money_of` reads that cell last:
        # blind to it, the journal was in neither the books nor the cash
        # events, and nothing was said.
        mkt = ('"March 12, 2025","Other","","","","","March 12, 2025","{v}","0.00","USD",'
               '"MKT - MARK TO MARKET"\n')
        parser, txs, err = _rbc(_RBC_H_AMOUNT, mkt.format(v="425.30"), _RBC_BUY_AMOUNT)
        self.assertEqual(parser.skip_classes(), ({"mark-to-market cash journal": 1}, {}, {}))
        self.assertEqual((len(txs), parser.money_fallbacks), (1, []))
        [line] = _lines(err, _ATTENTION)
        self.assertIn("rbc.csv: line 2: March 12, 2025 Other - qty=0 value=0 USD 'MKT - "
                      "MARK TO MARKET': a mark-to-market cash journal is in neither the "
                      "books nor the account's cash events", line)
        # A Value of 0 beside the Amount of 0 carries nothing: quiet.
        parser, _txs, err = _rbc(_RBC_H_AMOUNT, mkt.format(v="0.00"), _RBC_BUY_AMOUNT)
        self.assertEqual(parser.skip_classes()[0], {"mark-to-market cash journal": 1})
        self.assertEqual(_lines(err, _ATTENTION), [])

    # -- Kraken
    def test_kraken_a_reward_smaller_than_its_fee_is_not_consumed(self):
        dep = "L0,R0,2025-02-01 12:00:00,deposit,,currency,SOL,spot,2,0,2\n"
        row = "L1,R1,2025-03-01 12:00:00,earn,reward,currency,SOL,earn,{a},{f},1.95\n"
        self._unbooked_by_the_template(
            _kraken("kr_ledgers.csv", _KL_H + dep + row.format(a="0.10", f="0.15")),
            "Kraken Earn reward smaller than its fee",
            "2025-03-01 12:00:00 earn SOL moves 0.1 units (amount)")
        # The fee takes exactly the reward: the non-event it was.
        parser, _txs, err = _kraken("kr_ledgers.csv",
                                    _KL_H + dep + row.format(a="0.10", f="0.10"))
        self.assertEqual(parser.skip_classes(),
                         ({"Kraken Earn reward fully consumed by its fee": 1}, {}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_kraken_cash_priced_in_a_coin_is_no_forex_conversion(self):
        self._unbooked_by_the_template(
            _kraken("kr_trades.csv", _KT_H + _KT_BUY
                    + "T2,O2,USD/XBT,2025-02-11 10:00:00,buy,limit,0.000025,0.1,0,4000,,,\n"),
            "pair USD/XBT: cash priced in a coin (not modeled)",
            "2025-02-11 10:00:00 buy USD/XBT moves 4000 units (vol)")
        # Cash for cash: the conversion it was.
        parser, _txs, err = _kraken(
            "kr_trades.csv", _KT_H + _KT_BUY
            + "T2,O2,USD/CAD,2025-02-11 10:00:00,sell,limit,1.4,1400,0,1000,,,\n")
        self.assertEqual(parser.skip_classes(), (
            {"forex conversion USD/CAD (not modeled — docs/limits.md)": 1}, {}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_kraken_a_coin_fee_under_a_cent_is_units(self):
        parser = KrakenBrokerage()
        parser.stablecoins_as_cash = True
        _parse_file(parser, {"kr_ledgers.csv": _KL_H}, "kr_ledgers.csv")

        class _R:
            row = {"time": "2025-03-01 12:00:00", "type": "zzq", "asset": "XBT",
                   "amount": "0", "fee": "0.0001"}
        from taxjson.lib.brokerages import kraken
        parser._kr = kraken._KrParse.__new__(kraken._KrParse)
        parser._kr.kind = "ledgers"
        self.assertEqual(parser.money_of(_R),
                         "2025-03-01 12:00:00 zzq XBT moves 0.0001 units (fee)")

    # -- Questrade: a reason speaks of the Net Amount or of units alone
    def test_questrade_a_deposit_with_a_commission(self):
        self._unbooked_by_the_template(
            _qt(_QT_BUY, _qt_row("DEP", "Deposits", comm="-5.00", net="100.00")),
            "cash deposit/withdrawal (DEP)",
            "2025-04-01 action 'DEP' carries 100.00 (Net Amount), carries -5.00 (Commission)")
        parser, _txs, err = _qt(_QT_BUY, _qt_row("DEP", "Deposits", net="100.00"))
        self.assertEqual(parser.skip_classes(),
                         ({"cash deposit/withdrawal (DEP)": 1}, {}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def _leg(self, gross):
        return qrow(td="2025-04-01", action="DIS", sym="SAMPLQ",
                    desc="SAMPLQ CORP WTS SPINOFF DISTRIBUTION", qty="100", price="0.00",
                    gross=gross, comm="0.00", net="0.00", acct=_ACCT, act="Dividends",
                    atype="Individual")

    def test_questrade_a_chain_leg_with_a_gross_amount(self):
        label = "DIS corporate-action leg (quantity-bearing; booked by taxjson-corp-actions)"
        self._unbooked_by_the_template(
            _qt(_QT_BUY, self._leg("40.00")), label,
            "2025-04-01 action 'DIS' SAMPLQ moves 100 units (Quantity), carries 40.00 "
            "(Gross Amount)")
        parser, _txs, err = _qt(_QT_BUY, self._leg("0.00"))
        self.assertEqual(parser.skip_classes(), ({label: 1}, {}, {}))
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_questrade_a_chain_the_corporate_action_stage_cannot_book_is_its_unbooked(self):
        # The leg's reason says so: each leg is a non-event of the parse,
        # and a chain the stage cannot tell apart is its own UNBOOKED line,
        # named by the chain's first row.
        from _support.qt_disposals import QT_BUY, qt_dis
        from taxjson.lib import corp_actions
        chain = qt_dis("SPNA", 10) + qt_dis("SPNW", 5, "SPNW WT") + qt_dis("SPNX", -20, "SPNX WT")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "qt.csv"
            path.write_text(QH + QT_BUY + chain, encoding="utf-8")
            parser, err = QuestradeBrokerage(), io.StringIO()
            with contextlib.redirect_stderr(err):
                parser.parse_file(path)
            stage = io.StringIO()
            with contextlib.redirect_stderr(stage):
                events = corp_actions.parse_questrade_corporate_actions(path, "margin")
        known, reported, rest = parser.skip_classes()
        self.assertEqual((reported, rest, parser.money_fallbacks), ({}, {}, []))
        self.assertEqual(sum(n for k, n in known.items()
                             if k.startswith("DIS corporate-action leg")),
                         len(chain.splitlines()))
        self.assertEqual(events, [])
        [line] = _lines(stage.getvalue(), _UNBOOKED)
        self.assertIn("Questrade DIS chain (SPNA, SPNW, SPNX) nets -5 units", line)
        self.assertEqual(unbooked_line_key(line)[0].split(":")[:2], ["qt.csv", "3"])

    # -- a currency sign is no text to a parser that reads it
    def test_a_zero_with_a_currency_prefix_is_no_money(self):
        parser, _txs, err = _coinbase(
            "cb2,2025-03-01 12:00:00 UTC,Zzq Note,SOL,0,CAD,CA$0.00,CA$0.00,CA$0.00,CA$0.00,\n")
        self.assertEqual(parser.skip_classes(), ({}, {}, {"type Zzq Note": 1}))
        self.assertEqual((parser.money_fallbacks, _lines(err, _UNBOOKED)), ([], []))
        parser, _txs, err = _generic(_GENERIC_CSV + "2025-03-01,ZZQ,,0,0,C$0.00,0,CAD\n")
        self.assertEqual(parser.skip_classes(), ({}, {}, {"action ZZQ": 1}))
        self.assertEqual((parser.money_fallbacks, _lines(err, _UNBOOKED)), ([], []))


# ------------------------------------------------- the template's rule
class _PlantedRow(Row):
    __slots__ = ()


class _Planted(BaseBrokerage):
    """A parser of `Date,Action,Symbol,Quantity,Amount` rows that books a
    BUY and answers every other row the way its `answers` says, by
    action: the planted bug is a plain skip (or a non-event) of a row
    that carries money."""
    DEFAULT_ACCOUNT = "PLANTED"
    answers = {"FOOTER": lambda: Outcome.nonevent("totals footer",
                                                  money_ok="the sum of the rows above"),
               "NOTE": lambda: Outcome.nonevent("a note row"),
               "JNL": lambda: Outcome.skip("action JNL", money_ok="planted: allowed")}

    def read(self, path):
        import csv
        text = Path(path).read_text(encoding="utf-8")
        return [_PlantedRow(cells, line)
                for line, cells in enumerate(csv.DictReader(text.splitlines()), start=2)]

    def classify(self, row):
        action = row.cells["Action"]
        if action == "BUY":
            return Outcome.build()
        if action == "LATE":
            return Outcome.build()      # (its skip is found building)
        return self.answers.get(action, lambda: Outcome.skip(f"action {action}"))()

    def build(self, row):
        if row.cells["Action"] == "LATE":
            return Outcome.skip("found building")
        c = row.cells
        return [{"action": "BUYSELL", "date": c["Date"], "time": "09:30:00",
                 "date_settle": c["Date"], "symbol": c["Symbol"],
                 "quantity": float(c["Quantity"]), "currency": "CAD", "price": 1.0,
                 "fee": 0.0, "net_amount": float(c["Amount"]),
                 "gross_amount": float(c["Amount"]), "account": "PLANTED",
                 "description": "BUY"}]

    def money_of(self, row):
        c = row.cells
        carried = carried_text((("Quantity", c["Quantity"], True),
                                ("Amount", c["Amount"], False)))
        return f"{c['Date']} {c['Action']} {carried}" if carried else ""


class _PlantedNoMoneyOf(_Planted):
    money_of = BaseBrokerage.money_of


_PLANTED_H = "Date,Action,Symbol,Quantity,Amount\n"
_PLANTED_BUY = "2025-01-15,BUY,SAMPLQ,10,-100.00\n"


def _planted(*rows, cls=_Planted):
    return _parse_file(cls(), {"planted.csv": _PLANTED_H + _PLANTED_BUY + "".join(rows)},
                       "planted.csv")


class TestTheTemplateHoldsTheRule(unittest.TestCase):
    """Backlog TJ-5668: `BaseBrokerage.parse_rows` takes a skip or a
    non-event of a row that carries money as UNBOOKED, whatever the
    parser's branch said."""

    def test_a_plain_skip_of_a_money_row_is_unbooked(self):
        parser, txs, err = _planted("2025-03-01,ZZQ,SAMPLQ,0,125.00\n")
        self.assertEqual(len(txs), 1)
        self.assertEqual(parser.skip_classes(),
                         ({}, {"action ZZQ (see UNBOOKED warning)": 1}, {}))
        self.assertEqual(parser.money_fallbacks,
                         [(3, "skip", "action ZZQ", "2025-03-01 ZZQ carries 125.00 (Amount)")])
        [line] = _lines(err, _UNBOOKED)
        self.assertRegex(line, r"^warning: UNBOOKED: \[row=planted\.csv:3:[0-9a-f]{16}\] "
                               r"2025-03-01 ZZQ carries 125\.00 \(Amount\): the parser took "
                               r"the row for a row it does not know \(action ZZQ\) — NOT "
                               r"booked\.$")
        self.assertEqual(count_unbooked(err.splitlines()), 1)
        self.assertIn("note: book by hand (planted.csv): a row the parser has no branch "
                      "for that carries money or shares", err)
        # Reported: the skip summary does not list it again.
        self.assertEqual(_lines(err, _ATTENTION), [])
        counts = parser.row_counts()
        self.assertEqual((counts.seen, counts.consumed, counts.skipped, counts.unaccounted),
                         (2, 1, 1, 0))

    def test_units_count_as_money(self):
        parser, _txs, err = _planted("2025-03-01,ZZQ,SAMPLQ,5,0\n")
        self.assertEqual(len(parser.money_fallbacks), 1)
        self.assertIn("2025-03-01 ZZQ moves 5 units (Quantity)", err)

    def test_a_cell_that_is_no_number_counts_as_money(self):
        parser, _txs, err = _planted("2025-03-01,ZZQ,SAMPLQ,0,n/a\n")
        self.assertEqual(len(parser.money_fallbacks), 1)
        self.assertIn("has Amount 'n/a' (not a number)", err)

    def test_a_non_event_of_a_money_row_is_unbooked(self):
        parser, _txs, err = _planted("2025-03-01,NOTE,,0,7.00\n")
        self.assertEqual(parser.skip_classes(),
                         ({}, {"a note row (see UNBOOKED warning)": 1}, {}))
        self.assertIn("the parser took the row for a recognized non-event (a note row) — "
                      "NOT booked.", err)

    def test_a_skip_found_building_is_held_too(self):
        parser, _txs, err = _planted("2025-03-01,LATE,SAMPLQ,0,9.00\n")
        self.assertEqual(parser.skip_classes(),
                         ({}, {"found building (see UNBOOKED warning)": 1}, {}))
        self.assertEqual(len(_lines(err, _UNBOOKED)), 1)

    def test_a_row_of_no_money_stays_what_the_parser_said(self):
        parser, _txs, err = _planted("2025-03-01,ZZQ,SAMPLQ,0,0\n", "2025-03-02,NOTE,,,\n")
        self.assertEqual(parser.skip_classes(), ({"a note row": 1}, {}, {"action ZZQ": 1}))
        self.assertEqual(parser.money_fallbacks, [])
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_a_reason_keeps_the_answer(self):
        # A deliberate non-event (or skip) that carries money says why.
        parser, _txs, err = _planted("2025-12-31,FOOTER,,10,-100.00\n",
                                     "2025-03-01,JNL,,0,50.00\n")
        self.assertEqual(parser.skip_classes(),
                         ({"totals footer": 1}, {}, {"action JNL": 1}))
        self.assertEqual(parser.money_fallbacks, [])
        self.assertEqual(_lines(err, _UNBOOKED), [])

    def test_each_parse_starts_its_own_list(self):
        parser, _txs, _err = _planted("2025-03-01,ZZQ,SAMPLQ,0,125.00\n")
        self.assertEqual(len(parser.money_fallbacks), 1)
        _parse_file(parser, {"planted.csv": _PLANTED_H + _PLANTED_BUY}, "planted.csv")
        self.assertEqual(parser.money_fallbacks, [])

    def test_a_parser_that_skips_and_cannot_say_is_refused(self):
        # A parser bug (a TypeError, which no refusal catch takes for the
        # file's fault), whatever the row carries.
        with self.assertRaisesRegex(TypeError, r"_PlantedNoMoneyOf answers a skip or a "
                                               r"non-event and does not say what money a "
                                               r"row carries: define money_of\(row\)"):
            _planted("2025-03-01,ZZQ,SAMPLQ,0,0\n", cls=_PlantedNoMoneyOf)
        # One that never skips needs none; a reason needs none either.
        parser, txs, _err = _planted("2025-03-01,JNL,,0,50.00\n", cls=_PlantedNoMoneyOf)
        self.assertEqual((len(txs), parser.skip_classes()[2]), (1, {"action JNL": 1}))

    def test_money_of_answers_text(self):
        class Wrong(_Planted):
            def money_of(self, row):
                return True
        with self.assertRaisesRegex(TypeError, "money_of returned True"):
            _planted("2025-03-01,ZZQ,SAMPLQ,0,125.00\n", cls=Wrong)

    def test_a_reason_is_a_skips_or_a_non_events(self):
        self.assertEqual(Outcome.nonevent("x", money_ok="why").money_ok, "why")
        self.assertEqual(Outcome.skip("x").money_ok, "")
        # (a reported row's too, since the template holds it to the rule:
        # test_reported_rows_and_recounts_keep_the_money_rule)
        self.assertEqual(Outcome.reported("x", money_ok="why").money_ok, "why")
        for bad in (lambda: Outcome("consumed", "", (), "why"),
                    lambda: Outcome("build", "", (), "why"),
                    lambda: Outcome.nonevent("x", money_ok=True)):
            with self.assertRaisesRegex(TypeError, "money_ok is the reason"):
                bad()


class TestTheConformanceKitHoldsTheRule(unittest.TestCase):
    """`parsers.conformance`: each row the template took as UNBOOKED is a
    finding, on any parser's fixture folder; every registered parser says
    what a row carries."""

    def _folder(self, td, *rows):
        d = Path(td) / "planted"
        d.mkdir()
        (d / "sample.csv").write_text(_PLANTED_H + _PLANTED_BUY + "".join(rows),
                                      encoding="utf-8")
        return d

    def test_a_planted_skip_of_a_money_row_is_a_finding(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._folder(td, "2025-03-01,ZZQ,SAMPLQ,0,125.00\n")
            found, _rows, skipped = conformance.check(_Planted, d, update_golden=True,
                                                      account_phase=False)
        money = [f for f in found if "carries money or shares" in f]
        self.assertTrue(money, found)
        self.assertTrue(money[0].startswith(
            "line 3: a row that carries money or shares was answered skip 'action ZZQ'\n"
            "2025-03-01 ZZQ carries 125.00 (Amount): book the row, answer it through "
            "unbooked and Outcome.reported"), money[0])
        self.assertEqual(skipped, 1)

    def test_a_clean_folder_has_none(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._folder(td, "2025-03-01,ZZQ,SAMPLQ,0,0\n", "2025-12-31,FOOTER,,10,-100.00\n")
            found, _rows, _skipped = conformance.check(_Planted, d, update_golden=True,
                                                       account_phase=False)
        self.assertEqual([f for f in found if "money" in f], [], found)

    def test_a_parser_with_no_money_of_is_a_finding_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._folder(td, "2025-03-01,ZZQ,SAMPLQ,0,0\n")
            found, rows, skipped = conformance.check(_PlantedNoMoneyOf, d,
                                                     update_golden=True, account_phase=False)
        self.assertEqual((rows, skipped), (0, 0))
        [finding] = found
        self.assertTrue(finding.startswith("the parser defines no money_of\n"), finding)

    def test_a_parser_with_no_money_of_is_a_finding_on_a_fixture_with_no_skip(self):
        # The fixture has no skipped row, so the parse itself passes: the
        # kit asks the hook of every parser (a user's file would stop it).
        with tempfile.TemporaryDirectory() as td:
            d = self._folder(td)
            found, rows, _skipped = conformance.check(_PlantedNoMoneyOf, d,
                                                      update_golden=True, account_phase=False)
            clean, _rows, _s = conformance.check(_Planted, d, update_golden=True,
                                                 account_phase=False)
        self.assertEqual(rows, 1)
        self.assertEqual(len([f for f in found if f.startswith("the parser defines no "
                                                               "money_of\n")]), 1, found)
        self.assertEqual([f for f in clean if "money_of" in f], [])

    def test_a_row_with_no_line_or_cells_is_a_parser_bug(self):
        class Bare:
            line = None

        class NoCells(_Planted):
            def read(self, path):
                return [Bare()]

            def classify(self, row):
                return Outcome.skip("x")

            def money_of(self, row):
                return "carries 5 (Amount)"
        with self.assertRaisesRegex(TypeError, "has no line or cells to name it by"):
            _planted(cls=NoCells)

    def test_every_registered_parser_says_what_a_row_carries(self):
        for spec in registry.SPECS:
            with self.subTest(parser=spec.id):
                self.assertFalse(conformance.lacks_money_of(registry.parser_class(spec)))
        self.assertTrue(conformance.lacks_money_of(_PlantedNoMoneyOf))
        self.assertTrue(conformance.lacks_money_of(BaseBrokerage))


# ------------------------------------------------------------ run --strict
class TestRunStrict(unittest.TestCase):
    """`tjs run` shows each new UNBOOKED row on the console and `run
    --strict` refuses it."""

    CONFIG = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = [{cur}]\n\n[accounts.margin]\ntype = "taxable"\n')

    def _run(self, td, name, text, cur=""):
        root = Path(td)
        (root / "taxjson.toml").write_text(self.CONFIG.format(cur=cur), encoding="utf-8")
        folder = root / "inputs" / "margin"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
        env = _hermetic.environ(TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0", NO_COLOR="1",
                                PYTHONPATH=str(_paths.REPO / "src"))
        return subprocess.run(
            python_module_argv("taxjson.bin.taxjson_run",
                               ["-C", str(root), "run", "--no-input", "--strict"]),
            cwd=_paths.REPO, capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL, check=False)

    def _refused(self, r, shown):
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--strict", r.stderr)
        self.assertIn(shown, r.stdout + r.stderr)

    def test_questrade_zero_net_rows(self):
        sell = qrow(td="2025-06-20", action="Sell", sym="SAMPLQ", desc="SAMPLQ CORP",
                    qty="-100", price="15.00", gross="1500.00", comm="-9.95",
                    net="1490.05", acct=_ACCT, act="Trades", atype="Individual")
        for kind, (row, _label, cell) in _QT_ZERO_NET.items():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                r = self._run(td, "questrade_2025.csv", QH + _QT_BUY + sell + row)
                self._refused(r, cell)

    def test_ib_trades_row_of_an_unknown_category(self):
        with tempfile.TemporaryDirectory() as td:
            r = self._run(td, "ib_2025.csv",
                          HEAD + TRADES_H + _IB_BUY + _ib_trade("ZZQB", 0, 0, -1.25, "Bonds"),
                          cur='"USD"')
        self._refused(r, "Trades row in asset category 'Bonds' (ZZQB) carries Comm/Fee")

    def test_ib_fee_with_no_date_until_it_is_booked_by_its_key(self):
        # TJ-5667's repro: the run passed --strict and the fee was in no
        # total. Refused now; a .tt line carrying the row's key books it.
        text = HEAD + TRADES_H + _IB_BUY + _FEES_H + _IB_FEE_NO_DATE
        with tempfile.TemporaryDirectory() as td:
            r = self._run(td, "ib_2025.csv", text, cur='"USD"')
            self._refused(r, "Fees row 'Snapshot Quote Fee' carries Amount -10.00 USD")
            keys = {k[0] for k in map(unbooked_line_key, (
                ln.strip() for ln in (r.stdout + r.stderr).splitlines())) if k}
            [key] = keys
            (Path(td) / "inputs" / "margin" / "manual.tt").write_text(
                f"FEE 2025-03-31 10:00:00 USD 10.00 row={key}\n", encoding="utf-8")
            r = self._run(td, "ib_2025.csv", text, cur='"USD"')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("UNBOOKED", r.stdout + r.stderr)
            diags = "".join(p.read_text(encoding="utf-8")
                            for p in (Path(td) / "work").glob("*.diag"))
            self.assertIn(f"note: booked by hand (row={key} at inputs/margin/manual.tt:1): "
                          f"Fees row 'Snapshot Quote Fee'", diags)

    def test_webull_row_of_another_action_with_a_blank_currency(self):
        with tempfile.TemporaryDirectory() as td:
            r = self._run(td, "webull_2025.csv",
                          _WB_PRE + _H25 + _WB_BUY + ",03-03-2025,DIV" + _WB_DIV)
        self._refused(r, "03-03-2025 DIV SAMPLQ (amount 125.00)")


if __name__ == "__main__":
    unittest.main()
