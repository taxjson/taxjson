"""Two copies of one cash row in two exports, both booked (backlog TJ-5225,
TJ-5226).

TJ-5225: the cross-file check of a broker's id compared the events of one
book, kind and id, so one Coinbase ID that is a Deposit of 100 (a
CASHMOVE) in one export and a Subscription of 100 (a FLOW) in another was
two events, both kept, with no word. Now the events of one id are compared
whatever their kind: each of two exports holding an event of the id that
the other has no copy of (the same kind and content) is refused, as two
contents of one id are (TJ-5034). One export giving one id several kinds
on purpose (a Kraken deposit and its fee), the same in the other export,
or one export stating an event more of the id (a fee an older export did
not state), is no conflict.

TJ-5226: an older export with no ID column holding a deposit of 100 and a
newer one holding the same deposit with its ID and 120 were both booked,
220 for one deposit: the ID-less row was matched by content alone. Now an
ID-less event that no identified event matches, beside an identified event
of the same book, kind, day, currency and sign (and currencies, for a
conversion) that its export holds no copy of, is refused: one row the
broker restated or two events one export lacks, the figures differ by
reading. Two exports whose times do not meet (consecutive year reports
either side of UTC midnight, one local day) each lack the other's rows by
their dates, and a row that is a trade's too (a Convert's cash leg) is the
duplicate-rows rule's: neither is compared. All data synthetic.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from taxjson.lib import cash_events as CE
from taxjson.lib import cash_lines as CL
from taxjson.lib import timezones as TZ

from tax_rules import rule
from taxjson.rules import ids as R

CB_H = ("ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
        "Price at Transaction,Subtotal,Total (inclusive of Fees and/or Spread),"
        "Fees and/or Spread,Notes\n")
# An older layout with no ID column.
CB_H_OLD = CB_H.split(",", 1)[1]


def _row(typ, amount, row_id="CB-SYN-0001", day="2026-03-02"):
    cells = (f"{day} 16:24:11 UTC,{typ},USD,{amount},USD,1.00,{amount},{amount},0.00,"
             f"{typ} synthetic\n")
    return cells if row_id is None else f"{row_id},{cells}"


def _ev(kind, file, amount, bid="X-1", date="2026-03-02", cur="USD", **more):
    make = CL.move if kind == "CASHMOVE" else CL.flow
    e = make(date, cur, amount, where=file, desc=f"{kind.lower()} {amount}")
    e.update(file=file, book="coins/coinbase", label="coins", line_where=f"{file}:2")
    e.update(more)
    if bid:
        e["_broker_id"] = bid
    return e


def _coinbase(files, broker="coinbase", spans=False):
    """Each export's cash events as its parse builds them, with its file
    and book; `spans`: each with its export's time (the parser's
    `cash_span`), as the run's sidecar gives it (`_export_events`)."""
    from _support.parser_cash import parsed
    out = []
    with tempfile.TemporaryDirectory() as td, \
            patch.object(TZ, "local_tz_name", return_value="America/Toronto"):
        for name, (head, rows) in sorted(files.items()):
            (Path(td) / name).write_text(head + rows, encoding="utf-8")
        for name in sorted(files):
            parser = parsed(broker, Path(td) / name)
            span = {"_span": parser.cash_span} if spans and parser.cash_span else {}
            out += [dict(e, label="coins", broker=broker, file=name,
                         book=f"coins/{broker}", **span)
                    for e in parser.cash_events]
    return out


def _cb(typ, asset, qty, ts, rid, pc="USD", price="1.00", sub=None, notes=None):
    """A Coinbase row (`rid` None: the layout with no ID column)."""
    sub = qty if sub is None else sub
    cells = (f"{ts} UTC,{typ},{asset},{qty},{pc},{price},{sub},{sub},0.00,"
             f"{notes or typ + ' synthetic'}\n")
    return cells if rid is None else f"{rid},{cells}"


KR_H = "txid,refid,time,type,subtype,aclass,asset,amount,fee,balance\n"
# (an export's time: the first and last instant of its rows, UTC)
_DAY_SPAN = ("2026-03-02T09:00:00", "2026-03-02T21:00:00")


class TestOneIdTwoKinds(unittest.TestCase):
    """TJ-5225: one broker's id, another kind of event in each export."""

    @rule(R.CA_FX_07)
    def test_a_deposit_restated_as_a_subscription_is_refused(self):
        evs = _coinbase({"coinbase_old.csv": (CB_H, _row("Deposit", "100.00")),
                         "coinbase_new.csv": (CB_H, _row("Subscription", "100.00"))})
        self.assertEqual(sorted(e["kind"] for e in evs), ["CASHMOVE", "FLOW"])
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files(evs)
        msg = str(cm.exception)
        for part in ("coins/coinbase: the broker's id CB*** is one FLOW in "
                     "coinbase_new.csv:2 (Coinbase subscription USD, -100.00 USD) and one "
                     "CASHMOVE in coinbase_old.csv:2 (Coinbase deposit USD, +100.00 USD)",
                     "one row of the broker, read as two kinds of event",
                     "delete the wrong copy's row from its export (coinbase_new.csv:2 or "
                     "coinbase_old.csv:2), keeping both files (a file taken out would take its "
                     "other rows with it), then `tjs run`"):
            self.assertIn(part, msg)
        self.assertNotIn("CB-SYN-0001", msg)
        self.assertEqual(len(cm.exception.conflicts), 1)

    def test_the_run_and_the_checklist_read_it(self):
        # `id_conflicts` (the run's ATTENTION, the checklist's run step)
        # reads `_id_conflicts`: the same refusal.
        found = CE._id_conflicts([_ev("CASHMOVE", "a.csv", 100.0),
                                  _ev("FLOW", "b.csv", -100.0)])
        self.assertEqual(len(found), 1)
        self.assertIn("is one CASHMOVE in a.csv:2", found[0])

    def test_another_kind_of_the_same_amount_is_refused(self):
        # A deposit of 100 restated as an income of 100: the content alike,
        # the kind not.
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([_ev("CASHMOVE", "a.csv", 100.0), _ev("FLOW", "b.csv", 100.0)])
        self.assertIn("is one CASHMOVE in a.csv:2", str(cm.exception))
        self.assertIn("and one FLOW in b.csv:2", str(cm.exception))

    def test_several_kinds_of_one_id_alike_in_both_exports_are_one_event_each(self):
        # A Kraken deposit and its fee: one txid, two kinds, in each export.
        evs = [_ev("CASHMOVE", "a.csv", 100.0), _ev("FLOW", "a.csv", -1.0),
               _ev("CASHMOVE", "b.csv", 100.0), _ev("FLOW", "b.csv", -1.0)]
        kept = CE.dedup_across_files(evs)
        self.assertEqual(sorted((e["kind"], e["amount"]) for e in kept),
                         [("CASHMOVE", 100.0), ("FLOW", -1.0)])

    def test_an_event_more_of_the_id_in_one_export_is_no_conflict(self):
        # The fee an older export did not state: the newer one's kept.
        evs = [_ev("CASHMOVE", "a.csv", 100.0), _ev("FLOW", "a.csv", -1.0),
               _ev("CASHMOVE", "b.csv", 100.0)]
        self.assertEqual(len(CE.dedup_across_files(evs)), 2)

    def test_a_kind_and_an_amount_both_restated_says_the_amount(self):
        # The same kind restated in amount beside a kind only one holds: the
        # pair of one kind is named, as before.
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([_ev("CASHMOVE", "a.csv", 100.0), _ev("FLOW", "a.csv", -1.0),
                                   _ev("CASHMOVE", "b.csv", 120.0)])
        self.assertIn("of one CASHMOVE is in two exports with different content — the "
                      "copies differ in the amount: 100.00 in a.csv:2", str(cm.exception))

    def test_another_book_or_another_id_is_another_event(self):
        a = _ev("CASHMOVE", "a.csv", 100.0)
        self.assertEqual(len(CE.dedup_across_files(
            [a, dict(_ev("FLOW", "b.csv", -100.0), book="other/coinbase")])), 2)
        self.assertEqual(len(CE.dedup_across_files([a, _ev("FLOW", "b.csv", -100.0,
                                                           bid="X-9")])), 2)


class TestAnIdlessCopyOfAnotherAmount(unittest.TestCase):
    """TJ-5226: an ID-less row beside an identified one of another amount."""

    @rule(R.CA_FX_07)
    def test_an_old_export_without_ids_and_a_restated_deposit_are_refused(self):
        evs = _coinbase({"coinbase_old.csv": (CB_H_OLD, _row("Deposit", "100.00", None)),
                         "coinbase_new.csv": (CB_H, _row("Deposit", "120.00"))}, spans=True)
        self.assertEqual(sorted((e["amount"], bool(e.get("_broker_id"))) for e in evs),
                         [(100.0, False), (120.0, True)])
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files(evs)
        msg = str(cm.exception)
        for part in ("coins/coinbase: coinbase_old.csv:2, a row with no broker's id, is one "
                     "CASHMOVE of +100.00 USD on 2026-03-02 (Coinbase deposit USD) that "
                     "coinbase_new.csv does not hold, and coinbase_new.csv:2 (id CB***) one of "
                     "+120.00 USD (Coinbase deposit USD) that coinbase_old.csv does not",
                     "one row the broker restated, or two events one export lacks",
                     "One row: delete the wrong copy's row from its export (coinbase_old.csv:2 "
                     "or coinbase_new.csv:2), keeping both files",
                     "Two events: remove the row from coinbase_old.csv and write `CASHMOVE "
                     "2026-03-02 USD +100.00 ?` in a .tt file of the account's folder (a move's "
                     "how in place of `?`). Then `tjs run`"):
            self.assertIn(part, msg)
        self.assertNotIn("CB-SYN-0001", msg)
        self.assertEqual(CE._id_conflicts(evs), cm.exception.conflicts)
        # The exports' times not recorded (a sidecar of a run before they
        # were): refused, asking for the run that records them.
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([{k: v for k, v in e.items() if k != "_span"} for e in evs])
        self.assertIn("that coinbase_old.csv does not — the last run recorded no times for "
                      "coinbase_old.csv and coinbase_new.csv (a run before this version), so "
                      "whether each covers the other's row is not known: `tjs run`, then this "
                      "again", str(cm.exception))
        self.assertNotIn("Two events", str(cm.exception))

    @rule(R.CA_FX_07)
    def test_the_same_amount_is_one_event(self):
        kept = CE.dedup_across_files(_coinbase({
            "coinbase_old.csv": (CB_H_OLD, _row("Deposit", "100.00", None)),
            "coinbase_new.csv": (CB_H, _row("Deposit", "100.00"))}))
        self.assertEqual([e["amount"] for e in kept], [100.0])

    def test_a_conversion_restated_is_refused_with_its_line(self):
        def conv(file, to_amt, bid):
            e = dict(CL.conv("2026-03-02", "USD", 100, "CAD", to_amt, where=file,
                             desc="convert"), file=file, book="coins/coinbase",
                     line_where=f"{file}:3", _span=_DAY_SPAN)
            if bid:
                e["_broker_id"] = bid
            return e
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([conv("a.csv", 140, None), conv("b.csv", 150, "X-2")])
        msg = str(cm.exception)
        self.assertIn("a.csv:3, a row with no broker's id, is one FXCONV of 100.00 USD -> 140.00 "
                      "CAD", msg)
        self.assertIn("`FXCONV 2026-03-02 USD 100.00 CAD 140.00`", msg)

    def test_what_is_no_conflict(self):
        new = _ev("CASHMOVE", "b.csv", 120.0)
        # The ID-less row matched by an identified copy: one event.
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("CASHMOVE", "a.csv", 120.0, bid=""), new])), 1)
        # Another day, another currency or another kind: nothing ties them.
        for other in (_ev("CASHMOVE", "a.csv", 100.0, bid="", date="2026-03-03"),
                      _ev("CASHMOVE", "a.csv", 100.0, bid="", cur="EUR"),
                      _ev("FLOW", "a.csv", -100.0, bid="")):
            with self.subTest(f"{other['date']} {other['currency']} {other['kind']}"):
                self.assertEqual(len(CE.dedup_across_files([other, new])), 2)
        # The ID-less export holds the identified event too (with its own
        # copy of the 120): its 100 is a row of its own beside it.
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("CASHMOVE", "a.csv", 100.0, bid=""), _ev("CASHMOVE", "a.csv", 120.0, bid=""),
             new])), 2)
        # A third export holds the 100 with an id: the ID-less row is its copy.
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("CASHMOVE", "a.csv", 100.0, bid=""), new,
             _ev("CASHMOVE", "c.csv", 100.0, bid="X-3"),
             _ev("CASHMOVE", "c.csv", 120.0)])), 2)
        # Every row ID-less (IB, RBC, Questrade): the content rule alone.
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("CASHMOVE", "a.csv", 100.0, bid=""), _ev("CASHMOVE", "b.csv", 120.0, bid="")])),
            2)
        # One file: its own two rows (the parse's to tell apart).
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("CASHMOVE", "b.csv", 100.0, bid=""), new])), 2)
        # The identified export holds the ID-less row too (a row with no ID
        # beside the identified one): the older export's 100 is its copy,
        # and the 120 a row of its own.
        self.assertEqual(sorted(e["amount"] for e in CE.dedup_across_files(
            [_ev("CASHMOVE", "a.csv", 100.0, bid=""), _ev("CASHMOVE", "b.csv", 100.0, bid=""),
             new])), [100.0, 120.0])

    def test_the_way_out_writes_every_event_of_the_row(self):
        # A deposit and its fee on one row (a Kraken fee names its row in
        # `where` alone): removing the row takes out both.
        fee = _ev("FLOW", "a.csv", -1.0, bid="", _span=_DAY_SPAN, line_where=None,
                  where="a.csv:2")
        with self.assertRaises(CE.CashIdConflict) as cm:
            CE.dedup_across_files([_ev("CASHMOVE", "a.csv", 100.0, bid="", _span=_DAY_SPAN), fee,
                                   _ev("CASHMOVE", "b.csv", 120.0, _span=_DAY_SPAN)])
        self.assertIn("Two events: remove the row from a.csv and write what it books, each "
                      "line: `CASHMOVE 2026-03-02 USD +100.00 ?`; `CASHMOVE 2026-03-02 USD "
                      "-1.00 spot` in a .tt file", str(cm.exception))

    def test_a_row_the_way_out_could_not_move_is_not_compared(self):
        # A row with an event no .tt line books (a Hybrid Earn row's PARKED,
        # beside its fee): removing the row would take out more than its
        # lines give back.
        bare = [_ev("FLOW", "a.csv", -20.0, bid="", _span=_DAY_SPAN),
                dict(_ev("FLOW", "a.csv", -100.0, bid="", _span=_DAY_SPAN), kind="PARKED")]
        new = _ev("FLOW", "b.csv", -30.0, _span=_DAY_SPAN)
        self.assertEqual(CE._id_conflicts(bare + [new]), [])
        # (the FLOW alone: compared)
        self.assertEqual(len(CE._id_conflicts(bare[:1] + [new])), 1)


class TestWhatIsNotCompared(unittest.TestCase):
    """TJ-5226: rows that are no copy of each other by what the exports
    say: never refused."""

    YEARS = {  # (the 2025 report in the layout with no ID column)
        "CASHMOVE": ({"coinbase_2025.csv": (CB_H_OLD, _cb("Deposit", "USD", "100.00",
                                                           "2025-12-31 20:00:00", None)),
                      "coinbase_2026.csv": (CB_H, _cb("Deposit", "USD", "120.00",
                                                      "2026-01-01 02:00:00", "CB-SYN-0101"))}),
        "FLOW": ({"coinbase_2025.csv": (CB_H_OLD, _cb("Subscription", "USD", "30.00",
                                                       "2025-12-31 20:00:00", None)),
                  "coinbase_2026.csv": (CB_H, _cb("Subscription", "USD", "35.00",
                                                  "2026-01-01 02:00:00", "CB-SYN-0103"))}),
        "FXCONV": ({"coinbase_2025.csv": (CB_H_OLD, _cb(
            "Buy", "USDC", "100", "2025-12-31 20:00:00", None, pc="CAD", price="1.40",
            sub="140.00", notes="Bought 100 USDC for 140.00 CAD")),
            "coinbase_2026.csv": (CB_H, _cb(
                "Buy", "USDC", "200", "2026-01-01 02:00:00", "CB-SYN-0102", pc="CAD",
                price="1.40", sub="280.00", notes="Bought 200 USDC for 280.00 CAD"))}),
    }

    @rule(R.CA_FX_07)
    def test_consecutive_year_reports_either_side_of_utc_midnight(self):
        # 20:00 UTC on Dec 31 and 02:00 UTC on Jan 1: both Dec 31 in
        # Toronto, and no instant of one report is in the other's time.
        for kind, files in self.YEARS.items():
            with self.subTest(kind):
                evs = _coinbase(files, spans=True)
                mine = [e for e in evs if e["kind"] == kind]
                self.assertEqual([e["date"] for e in mine], ["2025-12-31"] * 2)
                self.assertEqual(len([e for e in CE.dedup_across_files(evs)
                                      if e["kind"] == kind]), 2)
                # Their times not known (a sidecar of an older run): the run
                # that records them asked for.
                with self.assertRaises(CE.CashIdConflict) as cm:
                    CE.dedup_across_files(_coinbase(files))
                self.assertIn("the last run recorded no times", str(cm.exception))

    def test_an_export_cut_mid_day(self):
        # The older export's rows end at 14:00 UTC, the newer's begin at
        # 20:00 UTC the same day: a deposit in each, two events.
        evs = _coinbase({"coinbase_old.csv": (CB_H_OLD, _cb("Deposit", "USD", "100.00",
                                                           "2026-03-02 14:00:00", None)),
                         "coinbase_new.csv": (CB_H, _cb("Deposit", "USD", "120.00",
                                                        "2026-03-02 20:00:00", "CB-SYN-0001"))},
                        spans=True)
        self.assertEqual(sorted(e["amount"] for e in CE.dedup_across_files(evs)), [100.0, 120.0])

    def test_exports_whose_times_meet_are_compared(self):
        # The 2026 report read from Dec 31 15:00 UTC on: it covers the
        # 2025 report's 20:00 row and does not hold it.
        files = dict(self.YEARS["CASHMOVE"])
        head, rows = files["coinbase_2026.csv"]
        files["coinbase_2026.csv"] = (head, _cb("Deposit", "USD", "5.00", "2025-12-31 15:00:00",
                                                "CB-SYN-0100") + rows)
        with self.assertRaises(CE.CashIdConflict):
            CE.dedup_across_files(_coinbase(files, spans=True))

    def test_a_kraken_blank_txid_row_and_the_next_ledgers_row(self):
        evs = _coinbase({
            "kraken_ledgers_2025.csv": (KR_H, ",R1,2025-12-31 20:00:00,deposit,,currency,"
                                              "ZUSD,1000,0,\n"),
            "kraken_ledgers_2026.csv": (KR_H, "L2,R2,2026-01-01 02:00:00,deposit,,currency,"
                                              "ZUSD,500,0,1500\n")}, broker="kraken", spans=True)
        moves = [e for e in CE.dedup_across_files(evs) if e["kind"] == "CASHMOVE"]
        self.assertEqual(sorted(e["amount"] for e in moves), [500.0, 1000.0])

    def test_a_deposit_beside_a_withdrawal_of_the_day(self):
        for bare, known in ((100.0, -70.0), (-40.0, 120.0)):
            with self.subTest(f"{bare} {known}"):
                self.assertEqual(len(CE.dedup_across_files(
                    [_ev("CASHMOVE", "a.csv", bare, bid=""), _ev("CASHMOVE", "b.csv", known)])),
                    2)
        self.assertEqual(len(CE.dedup_across_files(
            [_ev("FLOW", "a.csv", 5.0, bid=""), _ev("FLOW", "b.csv", -30.0)])), 2)

    @rule(R.CA_FX_07)
    def test_a_converts_cash_leg_is_the_trades(self):
        # A Convert of 100 USDC to ETH in the report with no ID column, a
        # Subscription of 30 USD the same Toronto day in the next report:
        # the Convert's row is the ETH's purchase too. Its times not known
        # either, and the two exports' times made to meet: not compared.
        files = {"coinbase_2025.csv": (CB_H_OLD, _cb(
                    "Receive", "USDC", "500", "2025-06-02 15:00:00", None)
                    + _cb("Convert", "USDC", "100", "2025-12-31 20:00:00", None,
                          notes="Converted 100 USDC to 0.05 ETH")),
                 "coinbase_2026.csv": (CB_H, _cb("Subscription", "USD", "30.00",
                                                 "2026-01-01 02:00:00", "CB-SYN-0103"))}
        for evs in (_coinbase(files), [dict(e, _span=("2025-01-01T00:00:00",
                                                       "2026-12-31T00:00:00"))
                                       for e in _coinbase(files)]):
            kept = CE.dedup_across_files(evs)
            self.assertEqual(sorted((e.get("leg") or "", e["amount"]) for e in kept
                                    if e["kind"] == "FLOW"),
                             [("", -30.0), ("trade", -100.0)])
            self.assertEqual(CE._id_conflicts(evs), [])


class TestAnIdlessCopyASecondAway(unittest.TestCase):
    """TJ-6286: the two exports hold one row each, so the times they cover
    are those seconds alone and do not meet."""

    def _amounts(self, old_at, new_at, old="100.00", new="120.00", typ="Deposit", bid="CB-SYN-1"):
        evs = _coinbase({"coinbase_old.csv": (CB_H_OLD, _cb(typ, "USD", old, old_at, None)),
                         "coinbase_new.csv": (CB_H, _cb(typ, "USD", new, new_at, bid))},
                        spans=True)
        return sorted(e["amount"] for e in CE.dedup_across_files(evs))

    @rule(R.CA_FX_07)
    def test_refused_naming_both_rows(self):
        at = "2026-03-02 16:24:"
        for typ in ("Deposit", "Withdrawal", "Subscription"):
            for a, b in (("11", "12"), ("12", "11")):
                with self.subTest(f"{typ} {a} {b}"), self.assertRaises(CE.CashIdConflict) as cm:
                    self._amounts(at + a, at + b, typ=typ)
                self.assertIn("coinbase_old.csv:2, a row with no broker's id",
                              str(cm.exception))
                self.assertIn("one row the broker restated, or two events", str(cm.exception))

    def test_a_kraken_row_with_a_blank_txid(self):
        evs = _coinbase({
            "kraken_ledgers_a.csv": (KR_H, ",R1,2026-03-02 16:24:11.9,deposit,,currency,"
                                           "ZUSD,100,1,\n"),
            "kraken_ledgers_b.csv": (KR_H, "L2,R2,2026-03-02 16:24:12.0,deposit,,currency,"
                                           "ZUSD,120,1,\n")}, broker="kraken", spans=True)
        with self.assertRaises(CE.CashIdConflict):
            CE.dedup_across_files(evs)

    @rule(R.CA_FX_07)
    def test_what_stays_two_events(self):
        # A second either side of midnight UTC (two year reports), two
        # seconds apart, and hours apart.
        for a, b in (("2025-12-31 23:59:59", "2026-01-01 00:00:00"),
                     ("2026-03-02 16:24:11", "2026-03-02 16:24:13"),
                     ("2026-03-02 14:00:00", "2026-03-02 20:00:00")):
            with self.subTest(a):
                self.assertEqual(self._amounts(a, b), [100.0, 120.0])

    def test_a_deposit_and_a_withdrawal_a_second_later(self):
        evs = _coinbase({
            "coinbase_old.csv": (CB_H_OLD, _cb("Deposit", "USD", "100.00",
                                               "2026-03-02 16:24:11", None)),
            "coinbase_new.csv": (CB_H, _cb("Withdrawal", "USD", "120.00",
                                           "2026-03-02 16:24:12", "CB-SYN-1"))}, spans=True)
        self.assertEqual(sorted(e["amount"] for e in CE.dedup_across_files(evs)),
                         [-120.0, 100.0])

    def test_the_rows_themselves_not_the_exports_edges(self):
        # The exports' times part by a second, at trades of a coin; the
        # deposits are hours apart: two.
        evs = _coinbase({
            "coinbase_old.csv": (CB_H_OLD, _cb("Deposit", "USD", "100.00", "2026-03-02 14:00:00",
                                               None)
                                 + _cb("Buy", "SOL", "50", "2026-03-02 16:24:11", None)),
            "coinbase_new.csv": (CB_H, _cb("Buy", "SOL", "90", "2026-03-02 16:24:12", "CB-SYN-1")
                                 + _cb("Deposit", "USD", "120.00", "2026-03-02 20:00:00",
                                       "CB-SYN-2"))}, spans=True)
        self.assertEqual(sorted(e["amount"] for e in CE.dedup_across_files(evs)
                                if e["kind"] == "CASHMOVE"), [100.0, 120.0])


class TestTheExportsTime(unittest.TestCase):
    """The first and last instant of an export's rows (the parser's
    `cash_span`): one file's, whatever the parser read before."""

    def test_a_parsers_next_file_has_its_own(self):
        import contextlib
        import io
        from taxjson.lib.brokerages.detect import same_broker_siblings
        from taxjson.parsers.registry import parser_class
        from taxjson.parsers.settings import ParseSettings
        parser = parser_class("kraken")()
        parser.configure(ParseSettings.for_country("canada"))
        parser.sibling_finder = same_broker_siblings
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stderr(io.StringIO()):
            for name, rows in (("a", "L1,R1,2026-02-03 15:00:00,deposit,,currency,ZUSD,1000,0,1000\n"
                                     "L2,R2,2026-02-05 15:00:00.25,deposit,,currency,ZUSD,5,0,1005\n"),
                               ("b", "")):
                (Path(td) / name).mkdir()
                p = Path(td) / name / "kraken_ledgers.csv"
                p.write_text(KR_H + rows, encoding="utf-8")
                parser.parse_file(p)
                if name == "a":
                    self.assertEqual(parser.cash_span,
                                     ("2026-02-03T15:00:00", "2026-02-05T15:00:00"))
        self.assertIsNone(parser.cash_span)


class TestTheCommandsRefuseThem(unittest.TestCase):
    """Refused where two contents of one id are: the cash commands exit 2,
    `tjs run` says an ATTENTION and `--strict` stops."""

    def _project(self, files, run=True):
        import json
        from _support.fx_cash_run import record_run
        from _support.suite_projects import accounts_files_project
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = accounts_files_project(
            Path(td.name), year=2026, accounts={"coins": "taxable"},
            files={f"coins/{name}": head + rows for name, (head, rows) in files.items()},
            settings='fx_cash_ledger = "v2"\nlocal_timezone = "America/Toronto"')
        root.chmod(0o700)
        if not run:
            (root / "work").mkdir()
            (root / "filed").mkdir()
            (root / "work" / "coins_sorted.json").write_text(json.dumps({"transactions": []}))
            with patch.object(TZ, "local_tz_name", return_value="America/Toronto"):
                record_run(root)
        return root

    FILES = {"coinbase_old.csv": (CB_H_OLD, _row("Deposit", "100.00", None)),
             "coinbase_new.csv": (CB_H, _row("Deposit", "120.00"))}

    @rule(R.CA_FX_07)
    def test_cash_exits_2_naming_both_rows(self):
        from _support.qt_spinoff import _cli
        root = self._project(self.FILES, run=False)
        for args in (("fx-cash", "--ledger", "v2"), ("cash",)):
            with self.subTest(args):
                r = _cli(root, *args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                for part in ("error:", "coinbase_old.csv:2, a row with no broker's id",
                             "coinbase_new.csv:2 (id CB***) one of +120.00 USD"):
                    self.assertIn(part, r.stderr)

    def test_the_run_says_it_and_strict_stops(self):
        from _support.qt_spinoff import _cli
        # And one id a Deposit in one export, a Subscription in another.
        files = {"coinbase_old.csv": self.FILES["coinbase_old.csv"],
                 "coinbase_new.csv": (CB_H, _row("Deposit", "120.00") + _row(
                     "Deposit", "50.00", "CB-SYN-0002", day="2026-03-05")),
                 "coinbase_more.csv": (CB_H, _row("Subscription", "50.00", "CB-SYN-0002",
                                                  day="2026-03-05"))}
        root = self._project(files)
        with open(root / "taxjson.toml", "a", encoding="utf-8") as f:
            f.write("crypto = true\n")         # (the last table: [accounts.coins])
        r = _cli(root, "run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = [ln for ln in (r.stdout + r.stderr).splitlines() if "ATTENTION" in ln]
        self.assertEqual(len(said), 2, said)
        self.assertTrue(any("a row with no broker's id" in ln for ln in said), said)
        self.assertTrue(any("is one FLOW in coinbase_more.csv:2" in ln for ln in said), said)
        self.assertIn("read as two kinds of event", r.stdout + r.stderr)
        r = _cli(root, "run", "--strict")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("--strict:", r.stderr)

    @rule(R.CA_FX_07)
    def test_consecutive_year_reports_are_booked(self):
        # The run's sidecar keeps each export's time: the two reports of
        # TestWhatIsNotCompared, either side of UTC midnight, refused nowhere.
        from _support.qt_spinoff import _cli
        root = self._project(TestWhatIsNotCompared.YEARS["CASHMOVE"])
        with open(root / "taxjson.toml", "a", encoding="utf-8") as f:
            f.write("crypto = true\n")         # (the last table: [accounts.coins])
        r = _cli(root, "run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("a row with no broker's id", r.stdout + r.stderr)
        r = _cli(root, "cash", "2025")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for amount in ("100.00", "120.00"):
            self.assertIn(amount, r.stdout)


if __name__ == "__main__":
    unittest.main()
