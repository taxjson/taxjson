"""TJ-5478: every overlapping cash row names its actual retained event.

Synthetic Coinbase exports and cash events; no user project is read.
"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support.parser_cash import parsed_cash_events
from taxjson.lib import cash_events as CE
from taxjson.lib import cash_lines as CL
from taxjson.lib import fx_cash_v2 as FX
from taxjson.lib import timezones as TZ


BOOK = "coins/coinbase"
HEADER = ("Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
          "Price at Transaction,Subtotal,Total (inclusive of Fees and/or Spread),"
          "Fees and/or Spread,Notes\n")
ROW = "2025-06-02 16:00:00 UTC,Deposit,USD,100,USD,1,100,100,0,Deposit USD\n"


def _move(file, row, bid="", amount=100, desc="deposit"):
    e = CL.move("2025-06-02", "USD", amount, desc=desc)
    return dict(e, file=file, line_where=f"{file}:{row}", label="coins",
                book=BOOK, _broker_id=bid)


def _line(text, n):
    e = CL.parse_line(text, f"cash.tt:{n}")
    return dict(e, label="coins", book=BOOK, file="cash.tt", book_problem="")


def _conversion(file, row, fee, bid=""):
    where = f"{file}:{row}"
    conv = CL.conv("2025-06-02", "CAD", 130, "USD", 100, where=where)
    commission = CL.flow("2025-06-02", "CAD", -fee, where=where, desc="commission")
    commission["_fee_of"] = where
    return [dict(e, file=file, line_where=where, label="coins", book=BOOK,
                 _broker_id=bid + suffix if bid else "")
            for e, suffix in ((conv, ":conv"), (commission, ":fee"))]


class TestCashSourceAliases(unittest.TestCase):
    def _owner(self, kept, row):
        hits = [e for e in kept if row in CE._rows_of(e)]
        self.assertEqual(len(hits), 1, (row, kept))
        return hits[0]

    def _ledger(self, kept, declarations):
        lines = [_line(f"CASHMOVE 2025-06-02 USD +100 cost={cost} row={row}", n)
                 for n, (row, cost) in enumerate(declarations, 1)]
        CE.apply_declarations(kept, lines, "CAD")
        self.assertTrue(all(e.get("matched") for e in lines), lines)
        self.assertEqual(CE.refused_lines(lines, "CAD"), [])
        lines += [_line("CASHOPEN 2025-01-01 USD 0 0", 10),
                  _line(f"CASHBAL 2025-12-31 USD {100 * len(declarations)}", 11)]
        ledger = FX.build([], {"events": kept, "lines": lines, "problems": [],
                               "stablecoins_as_cash": True}, "CAD", 2025,
                          lambda c, d: 1.3, country="canada")
        self.assertEqual(ledger["status"], "computed", ledger.get("problems"))
        self.assertEqual(ledger["pools_year_end"], {
            "USD": {"units": 100 * len(declarations),
                    "acb": sum(cost for _, cost in declarations)}})

    def test_coinbase_old_row_declaration_survives_new_identified_export(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(TZ, "local_tz_name", return_value="America/Toronto"):
            exports = []
            for name, bid in (("old.csv", ""), ("new.csv", "CB-SYN1,")):
                path = Path(td) / name
                path.write_text(("ID," if bid else "") + HEADER + bid + ROW,
                                encoding="utf-8")
                exports.append([dict(e, label="coins", book=BOOK, broker="coinbase",
                                     file=name)
                                for e in parsed_cash_events("coinbase", path)])
        for order in (exports[:1], exports, exports[::-1]):
            with self.subTest(files=[es[0]["file"] for es in order]):
                kept = CE.dedup_across_files(copy.deepcopy(sum(order, [])))
                self.assertEqual(len(kept), 1)
                self._ledger(kept, [("old.csv:2", 130)])
                if len(order) == 2:
                    self.assertIs(self._owner(kept, "old.csv:2"),
                                  self._owner(kept, "new.csv:2"))

    def test_two_old_rows_remain_separate_with_one_or_two_identified_events(self):
        old = [_move("old.csv", 2), _move("old.csv", 3)]
        for ids in (("CB-A",), ("CB-A", "CB-B")):
            new = [_move("new.csv", i, bid) for i, bid in enumerate(ids, 2)]
            for order in (old + new, new + old):
                with self.subTest(ids=ids, first=order[0]["file"]):
                    kept = CE.dedup_across_files(copy.deepcopy(order))
                    self.assertEqual(len(kept), 2)
                    self.assertIsNot(self._owner(kept, "old.csv:2"),
                                     self._owner(kept, "old.csv:3"))
                    self._ledger(kept, [("old.csv:2", 130), ("old.csv:3", 170)])

    def test_same_file_identified_row_reserves_its_event(self):
        old = [_move("old.csv", 2, "CB-A"), _move("old.csv", 3)]
        new = [_move("new.csv", 2, "CB-A"), _move("new.csv", 3, "CB-B")]
        for order in (old, old + new, new + old):
            with self.subTest(first=order[0]["file"], n=len(order)):
                kept = CE.dedup_across_files(copy.deepcopy(order))
                self.assertEqual(len(kept), 2)
                a = self._owner(kept, "old.csv:2")
                b = self._owner(kept, "old.csv:3")
                self.assertIsNot(a, b)
                if len(order) == 4:
                    self.assertEqual(b["_broker_id"], "CB-B")
                self._ledger(kept, [("old.csv:2", 130), ("old.csv:3", 170)])

    def test_bare_row_matches_through_identified_copy_with_another_description(self):
        events = [_move("first.csv", 2, "CB-A", desc="new description"),
                  _move("second.csv", 2, "CB-A"), _move("old.csv", 2)]
        for order in (events, events[::-1]):
            with self.subTest(first=order[0]["file"]):
                kept = CE.dedup_across_files(copy.deepcopy(order))
                self.assertEqual(len(kept), 1)
                self.assertEqual(set(CE._rows_of(kept[0])),
                                 {"first.csv:2", "second.csv:2", "old.csv:2"})
                self._ledger(kept, [("old.csv:2", 130)])

    def test_alternate_descriptions_do_not_consume_one_id_twice(self):
        events = [_move("first.csv", 2, "CB-A", desc="alternate"),
                  _move("second.csv", 2, "CB-A"),
                  _move("second.csv", 3, "CB-B"),
                  _move("old.csv", 2), _move("old.csv", 3, desc="alternate")]
        for order in (events, events[::-1]):
            with self.subTest(first=order[0]["file"]):
                kept = CE.dedup_across_files(copy.deepcopy(order))
                self.assertEqual(len(kept), 2)
                self.assertEqual(self._owner(kept, "old.csv:2")["_broker_id"], "CB-B")
                self.assertEqual(self._owner(kept, "old.csv:3")["_broker_id"], "CB-A")
                self._ledger(kept, [("old.csv:2", 130), ("old.csv:3", 170)])

    def test_distinct_ids_and_different_content_never_take_each_others_rows(self):
        controls = [_move("other.csv", 2, "CB-B"),
                    dict(_move("other.csv", 2), book="other/coinbase"),
                    dict(_move("other.csv", 2), kind="FLOW")]
        for other in controls:
            with self.subTest(other=other):
                events = [_move("new.csv", 2, "CB-A"), other]
                kept = CE.dedup_across_files(events)
                self.assertEqual(len(kept), 2)
                self.assertIsNot(self._owner(kept, "new.csv:2"),
                                 self._owner(kept, "other.csv:2"))
        # An ID-less row of another content (amount, description) on the
        # identified row's day, each export lacking the other's row: one
        # row restated or two events, refused naming both (TJ-5226; both
        # were kept, 200 or 220 for what may be one deposit).
        for other in (_move("other.csv", 2, amount=120),
                      _move("other.csv", 2, desc="other deposit")):
            with self.subTest(other=other):
                with self.assertRaises(CE.CashIdConflict) as cm:
                    CE.dedup_across_files([_move("new.csv", 2, "CB-A"), other])
                self.assertIn("other.csv:2, a row with no broker's id", str(cm.exception))

    def test_idless_overlap_keeps_multiplicity_and_file_tiebreak(self):
        events = [_move("a.csv", 2), _move("z.csv", 2), _move("z.csv", 3)]
        for order in (events, events[::-1]):
            kept = CE.dedup_across_files(copy.deepcopy(order))
            self.assertEqual(len(kept), 2)
            self.assertEqual({e["file"] for e in kept}, {"z.csv"})
            self.assertIn("a.csv:2", sum((CE._rows_of(e) for e in kept), []))
            self.assertIsNot(self._owner(kept, "z.csv:2"), self._owner(kept, "z.csv:3"))

    def test_many_identical_observations_do_not_require_recursive_matching(self):
        count = 1100
        old = [_move("old.csv", i + 2) for i in range(count)]
        new = [_move("new.csv", i + 2, f"CB-SYN-{i}") for i in range(count)]
        kept = CE.dedup_across_files(old + new)
        self.assertEqual(len(kept), count)
        old_rows = [{row for row in CE._rows_of(e) if row.startswith("old.csv:")}
                    for e in kept]
        self.assertTrue(all(len(rows) == 1 for rows in old_rows))
        self.assertEqual(set().union(*old_rows), {e["line_where"] for e in old})
        again = CE.dedup_across_files(kept)
        self.assertEqual([CE._rows_of(e) for e in again], [CE._rows_of(e) for e in kept])

    def test_identical_bare_multisets_match_independently_of_row_and_file_order(self):
        identified = [_move("id1.csv", 2, "CB-A", desc="alternate"),
                      _move("id2.csv", 2, "CB-A")]
        for descriptions in (("deposit", "alternate"), ("alternate", "deposit")):
            old = [_move("old.csv", 2), _move("old.csv", 3, desc="alternate")]
            other = [_move("other.csv", i, desc=desc)
                     for i, desc in enumerate(descriptions, 2)]
            for order in (identified + old + other, other + old + identified[::-1]):
                with self.subTest(descriptions=descriptions, first=order[0]["file"]):
                    kept = CE.dedup_across_files(copy.deepcopy(order))
                    self.assertEqual(len(kept), 2)
                    self.assertIsNot(self._owner(kept, "old.csv:2"),
                                     self._owner(kept, "old.csv:3"))
                    for e in other:
                        old_row = "old.csv:2" if e["desc"] == "deposit" else "old.csv:3"
                        self.assertIs(self._owner(kept, e["line_where"]),
                                      self._owner(kept, old_row))

    def test_conversion_matching_preserves_the_linked_commission(self):
        old = _conversion("old.csv", 2, 1) + _conversion("old.csv", 3, 2)
        for overlapping_fee in (1, 2):
            new = _conversion("new.csv", 2, overlapping_fee, "CB-SYN1")
            for order in (old + new, new + old):
                with self.subTest(fee=overlapping_fee, first=order[0]["file"]):
                    kept = CE.dedup_across_files(copy.deepcopy(order))
                    conversions = [e for e in kept if e["kind"] == "FXCONV"]
                    fees = [e for e in kept if e["kind"] == "FLOW"]
                    self.assertEqual(len(conversions), 2)
                    self.assertEqual(sorted(e["amount"] for e in fees), [-2, -1])
                    old_row = f"old.csv:{overlapping_fee + 1}"
                    self.assertIs(self._owner(conversions, old_row),
                                  self._owner(conversions, "new.csv:2"))
                    lines = [_line("CASHOPEN 2025-01-01 USD 0 0", 1),
                             _line("CASHBAL 2025-12-31 USD 200", 2)]
                    ledger = FX.build([], {"events": kept, "lines": lines, "problems": [],
                                           "stablecoins_as_cash": True}, "CAD", 2025,
                                      lambda c, d: 1.3, country="canada")
                    self.assertEqual(ledger["status"], "computed", ledger.get("problems"))
                    self.assertEqual(ledger["pools_year_end"], {"USD": {"units": 200, "acb": 263}})

    def test_deferred_identified_conversion_fee_keeps_its_copy_rows(self):
        old = _conversion("old.csv", 2, 1, "CB-SYN1")
        new = _conversion("new.csv", 2, 1, "CB-SYN1")
        for order in (old + new, new + old):
            kept = CE.dedup_across_files(copy.deepcopy(order))
            self.assertEqual(len(kept), 2)
            for e in kept:
                self.assertEqual(set(CE._rows_of(e)), {"old.csv:2", "new.csv:2"})


if __name__ == "__main__":
    unittest.main()
