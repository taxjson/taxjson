"""The money rule holds the two answers it trusted: a `reported` row and a
count moved or made with no row to ask (the architecture re-read of
2026-12-05, parsers N1; the open half of backlog TJ-5657).

"A row that moves money or shares is never a plain skip" was checked for a
skip and a non-event (`BaseBrokerage._held_to_money_rule`, TJ-5668).
`Outcome.reported` passed untouched: it says the parser's own line reports the
row, and nothing checked that a line was written, so a new branch that
answered `reported` for a row with an amount and wrote nothing left nothing on
the console, nothing in the skip summary and a clean conformance run: quieter
than the plain skip the rule was built to stop. `recount` (rows a finish moves
out of the consumed count) and the counts a `read` makes (`count_nonevent`,
`count_skip`) have no row at all.

Here, on a planted parser of made-up rows:
- a `reported` answer stands when the parse has asked the row's UNBOOKED key
  by then (`unbooked` or `unbooked_key`, in `read` or in the row's own turn),
  when it says where the row is said instead (`money_ok`), or when the row
  carries nothing; otherwise the template writes the row's UNBOOKED line
  itself and the conformance kit reports the branch;
- a `recount` to a skip, a non-event or a reported row, and a count made
  outside an Outcome, name their reason or are refused as a parser bug,
  whatever the file holds;
- and in src: every `recount` and every direct count in the parsers is written
  with its reason (a branch no fixture reaches would otherwise refuse a
  user's file).

Synthetic data only (a made-up ticker, SAMPLQ)."""
import ast
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import _paths
from taxjson.lib.brokerages.base import BaseBrokerage, carried_text, count_unbooked
from taxjson.parsers import conformance
from taxjson.parsers.protocol import MONEY_CHECKED_KINDS, Outcome, Row

_UNBOOKED = "warning: UNBOOKED:"
_H = "Date,Action,Symbol,Quantity,Amount\n"
_BUY = "2025-01-15,BUY,SAMPLQ,10,-100.00\n"


class _Row(Row):
    __slots__ = ()


class _Planted(BaseBrokerage):
    """A parser of `Date,Action,Symbol,Quantity,Amount` rows that books a BUY
    and answers every other action `reported`, each the way its name says."""
    DEFAULT_ACCOUNT = "PLANTED"

    def read(self, path):
        import csv
        self._path = path
        rows = [_Row(cells, line) for line, cells in enumerate(
            csv.DictReader(Path(path).read_text(encoding="utf-8").splitlines()), start=2)]
        for r in rows:
            if r.cells["Action"] == "EARLY":        # (its line written here, in read)
                self.unbooked(path, r.line, r.cells, "an EARLY row — NOT booked.")
        return rows

    def classify(self, row):
        action = row.cells["Action"]
        if action in ("BUY", "LATE"):
            return Outcome.build()
        if action == "SAID":                        # its own UNBOOKED line, then reported
            self.unbooked(self._path, row.line, row.cells, "a SAID row — NOT booked.")
        elif action == "KEYED":                     # the key asked; the line is the finish's
            self.unbooked_key(self._path, row.line, row.cells)
        elif action == "OTHER":                     # a key, but another row's
            self.unbooked_key(self._path, row.line - 1, {"Action": "BUY"})
        elif action == "NOTED":
            return Outcome.reported("action NOTED", money_ok="planted: its own note says it")
        return Outcome.reported(f"action {action}")

    def build(self, row):
        if row.cells["Action"] == "LATE":
            return Outcome.reported("found building")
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


def _parse(*rows, cls=_Planted, parser=None):
    parser = parser or cls()
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "planted.csv"
        f.write_text(_H + _BUY + "".join(rows), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            txs = parser.parse_file(f)
    return parser, txs, err.getvalue()


def _unbooked(err):
    return [ln for ln in err.splitlines() if ln.startswith(_UNBOOKED)]


class TestAReportedRowIsHeld(unittest.TestCase):

    def test_reported_is_a_kind_the_rule_checks(self):
        self.assertEqual(MONEY_CHECKED_KINDS, ("skip", "nonevent", "reported"))

    def test_a_reported_money_row_with_no_line_is_unbooked_by_the_template(self):
        parser, txs, err = _parse("2025-03-01,QUIET,SAMPLQ,0,125.00\n")
        self.assertEqual(len(txs), 1)
        self.assertEqual(parser.money_fallbacks,
                         [(3, "reported", "action QUIET",
                           "2025-03-01 QUIET carries 125.00 (Amount)")])
        [line] = _unbooked(err)
        self.assertRegex(line, r"^warning: UNBOOKED: \[row=planted\.csv:3:[0-9a-f]{16}\] "
                               r"2025-03-01 QUIET carries 125\.00 \(Amount\): the parser took "
                               r"the row for a row its own line reports, and wrote none "
                               r"\(action QUIET\) — NOT booked\.$")
        self.assertEqual(count_unbooked(err.splitlines()), 1)
        self.assertEqual(parser.skip_classes(),
                         ({}, {"action QUIET (see UNBOOKED warning)": 1}, {}))
        counts = parser.row_counts()
        self.assertEqual((counts.seen, counts.consumed, counts.skipped, counts.unaccounted),
                         (2, 1, 1, 0))

    def test_units_and_a_cell_that_is_no_number_count(self):
        for row, said in (("2025-03-01,QUIET,SAMPLQ,5,0\n", "moves 5 units (Quantity)"),
                          ("2025-03-01,QUIET,SAMPLQ,0,n/a\n", "has Amount 'n/a'")):
            with self.subTest(row=row):
                parser, _txs, err = _parse(row)
                self.assertEqual(len(parser.money_fallbacks), 1)
                self.assertIn(said, err)

    def test_one_found_building_is_held_too(self):
        parser, _txs, err = _parse("2025-03-01,LATE,SAMPLQ,0,9.00\n")
        self.assertEqual([f[1:3] for f in parser.money_fallbacks],
                         [("reported", "found building")])
        self.assertEqual(len(_unbooked(err)), 1)

    def test_the_parsers_own_line_in_the_rows_turn_stands(self):
        for action in ("SAID", "KEYED"):
            with self.subTest(action):
                parser, _txs, err = _parse(f"2025-03-01,{action},SAMPLQ,0,125.00\n")
                self.assertEqual(parser.money_fallbacks, [])
                self.assertEqual(parser.skip_classes(), ({}, {f"action {action}": 1}, {}))
                # (SAID wrote its line; KEYED's is its finish's to write)
                self.assertEqual(len(_unbooked(err)), 1 if action == "SAID" else 0)
                self.assertNotIn("its own line reports, and wrote none", err)

    def test_a_line_written_in_read_stands(self):
        parser, _txs, err = _parse("2025-03-01,EARLY,SAMPLQ,0,125.00\n")
        self.assertEqual(parser.money_fallbacks, [])
        [line] = _unbooked(err)
        self.assertIn("an EARLY row — NOT booked.", line)

    def test_a_key_asked_for_another_row_does_not_count(self):
        parser, _txs, err = _parse("2025-03-01,OTHER,SAMPLQ,0,125.00\n")
        self.assertEqual([f[:3] for f in parser.money_fallbacks],
                         [(3, "reported", "action OTHER")])
        self.assertEqual(len(_unbooked(err)), 1)

    def test_a_key_asked_after_the_answer_does_not_count(self):
        class Later(_Planted):
            def finish(self, transactions, path):
                self.unbooked(path, 3, {"Action": "QUIET"}, "said at the finish.")
                return transactions
        parser, _txs, err = _parse("2025-03-01,QUIET,SAMPLQ,0,125.00\n", cls=Later)
        self.assertEqual(len(parser.money_fallbacks), 1)
        self.assertEqual(len(_unbooked(err)), 2)

    def test_a_reason_keeps_the_answer(self):
        parser, _txs, err = _parse("2025-03-01,NOTED,SAMPLQ,0,125.00\n")
        self.assertEqual(parser.money_fallbacks, [])
        self.assertEqual(parser.skip_classes(), ({}, {"action NOTED": 1}, {}))
        self.assertEqual(_unbooked(err), [])

    def test_a_row_of_no_money_stays_what_the_parser_said(self):
        parser, _txs, err = _parse("2025-03-01,QUIET,SAMPLQ,0,0\n", "2025-03-02,QUIET,,,\n")
        self.assertEqual(parser.money_fallbacks, [])
        self.assertEqual(parser.skip_classes(), ({}, {"action QUIET": 2}, {}))
        self.assertEqual(_unbooked(err), [])

    def test_each_parse_starts_with_no_key_asked(self):
        # The first file's line 3 is said by the parser; the second file's
        # line 3 is another row, of the same name's file.
        parser, _txs, _err = _parse("2025-03-01,SAID,SAMPLQ,0,125.00\n")
        self.assertEqual(parser.money_fallbacks, [])
        _parse("2025-03-01,QUIET,SAMPLQ,0,125.00\n", parser=parser)
        self.assertEqual([f[:3] for f in parser.money_fallbacks],
                         [(3, "reported", "action QUIET")])

    def test_a_parser_that_reports_and_cannot_say_is_refused(self):
        class NoMoneyOf(_Planted):
            money_of = BaseBrokerage.money_of
        with self.assertRaisesRegex(TypeError, r"define money_of\(row\)"):
            _parse("2025-03-01,QUIET,SAMPLQ,0,0\n", cls=NoMoneyOf)
        # (asked only of a row whose line the parse did not write)
        parser, _txs, _err = _parse("2025-03-01,SAID,SAMPLQ,0,125.00\n", cls=NoMoneyOf)
        self.assertEqual(parser.money_fallbacks, [])

    def test_the_conformance_kit_reports_the_branch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "planted"
            d.mkdir()
            (d / "sample.csv").write_text(_H + _BUY + "2025-03-01,QUIET,SAMPLQ,0,125.00\n"
                                          "2025-03-02,SAID,SAMPLQ,0,5.00\n", encoding="utf-8")
            found, _rows, skipped = conformance.check(_Planted, d, update_golden=True,
                                                      account_phase=False)
        money = [f for f in found if "carries money or shares" in f]
        self.assertEqual(len(money), 1, found)
        self.assertTrue(money[0].startswith(
            "line 3: a row that carries money or shares was answered reported 'action QUIET'\n"
            "2025-03-01 QUIET carries 125.00 (Amount): book the row, answer it through "
            "unbooked and Outcome.reported"), money[0])
        self.assertIn("Outcome.reported(..., money_ok=...)", money[0])
        self.assertEqual(skipped, 2)


class _Finishing(_Planted):
    """The planted parser with a consumed PAIR row its finish moves, and a
    footer its read counts, each as the class says."""
    move = staticmethod(lambda: Outcome.nonevent("leg", money_ok="planted: booked elsewhere"))
    footer = dict(money_ok="planted: a footer line, not a row")
    count = "count_nonevent"

    def read(self, path):
        rows = super().read(path)
        self._rows_seen += 1
        getattr(self, self.count)("footer", **self.footer)
        return rows

    def classify(self, row):
        if row.cells["Action"] == "PAIR":
            return Outcome.consumed()
        return super().classify(row)

    def finish(self, transactions, path):
        self.recount(self.move())
        return transactions


_PAIR = "2025-03-01,PAIR,SAMPLQ,5,125.00\n"


class TestACountWithNoRowNamesItsReason(unittest.TestCase):

    def test_a_reasoned_move_and_count_are_counted_as_before(self):
        parser, txs, err = _parse(_PAIR, cls=_Finishing)
        self.assertEqual(len(txs), 1)
        self.assertEqual(parser.skip_classes(), ({"leg": 1, "footer": 1}, {}, {}))
        self.assertEqual(parser.row_counts().unaccounted, 0)
        self.assertEqual((_unbooked(err), parser.money_fallbacks), ([], []))

    def test_a_move_out_of_the_books_without_a_reason_is_refused(self):
        for label, move in (("a non-event", lambda: Outcome.nonevent("leg")),
                            ("a skip", lambda: Outcome.skip("leg")),
                            ("a reported row", lambda: Outcome.reported("leg")),
                            ("a blank reason", lambda: Outcome.nonevent("leg", money_ok="  "))):
            with self.subTest(label):
                cls = type("Moves", (_Finishing,), {"move": staticmethod(move)})
                with self.assertRaisesRegex(TypeError, r"recount of \w+ 'leg' without a "
                                                       r"reason"):
                    _parse(_PAIR, cls=cls)

    def test_the_refusal_does_not_wait_for_a_row_with_money(self):
        # A parser bug, whatever the file: a PAIR row of nothing is refused too.
        cls = type("Moves", (_Finishing,), {"move": staticmethod(lambda: Outcome.skip("leg"))})
        with self.assertRaisesRegex(TypeError, "without a reason"):
            _parse("2025-03-01,PAIR,,,\n", cls=cls)

    def test_each_kind_moves_with_its_reason(self):
        for kind, want in (("skip", ({"footer": 1}, {}, {"leg": 1})),
                           ("reported", ({"footer": 1}, {"leg": 1}, {}))):
            with self.subTest(kind):
                cls = type("Moves", (_Finishing,), {"move": staticmethod(
                    lambda k=kind: getattr(Outcome, k)("leg", money_ok="planted: said"))})
                parser, _txs, _err = _parse(_PAIR, cls=cls)
                self.assertEqual(parser.skip_classes(), want)

    def test_a_move_into_the_books_needs_none(self):
        class Pairs(_Planted):
            def finish(self, transactions, path):
                self.recount(Outcome.consumed(), was=Outcome.reported("action KEYED"))
                return transactions
        parser, _txs, _err = _parse("2025-03-01,KEYED,SAMPLQ,0,125.00\n", cls=Pairs)
        self.assertEqual((parser.row_counts().consumed, parser.skip_classes()),
                         (2, ({}, {}, {})))

    def test_a_count_made_in_read_names_its_reason(self):
        for count in ("count_nonevent", "count_skip"):
            for label, footer in (("none", {}), ("blank", dict(money_ok=""))):
                with self.subTest(count=count, reason=label):
                    cls = type("Counts", (_Finishing,), {"count": count, "footer": footer})
                    with self.assertRaisesRegex(TypeError, "money_ok"):
                        _parse(_PAIR, cls=cls)
        cls = type("Counts", (_Finishing,), {"count": "count_skip"})
        parser, _txs, _err = _parse(_PAIR, cls=cls)
        self.assertEqual(parser.skip_classes(), ({"leg": 1}, {}, {"footer": 1}))


def _parser_calls(names):
    """[(file, line, call)] of the calls of `names` in the parsers' sources
    (src/taxjson/lib/brokerages, src/taxjson/parsers), the template's own
    aside."""
    out = []
    for folder in ("lib/brokerages", "parsers"):
        for p in sorted((_paths.SRC / "taxjson" / folder).rglob("*.py")):
            rel = f"{folder}/{p.name}"
            if rel == "lib/brokerages/base.py":
                continue
            for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) in names:
                    out.append((rel, node.lineno, node))
    return out


class TestEveryParserSiteNamesItsReason(unittest.TestCase):
    """In src: a `recount` or a direct count without its reason would be
    refused only when a file reaches its branch. Each is written with it."""

    def test_every_recount_out_of_the_books_is_written_with_its_reason(self):
        calls = _parser_calls({"recount"})
        self.assertGreaterEqual(len(calls), 9)          # (the scan sees them)
        moved_out = 0
        for rel, line, call in calls:
            now = call.args[0] if call.args else None
            self.assertIsInstance(now, ast.Call, f"{rel}:{line}: recount's Outcome is "
                                                 f"written at the call")
            kind = getattr(now.func, "attr", None)
            self.assertEqual(getattr(now.func.value, "id", None), "Outcome", f"{rel}:{line}")
            if kind == "consumed":
                continue
            moved_out += 1
            self.assertIn(kind, MONEY_CHECKED_KINDS, f"{rel}:{line}")
            self.assertIn("money_ok", [k.arg for k in now.keywords],
                          f"{rel}:{line}: recount to Outcome.{kind} names no reason")
        self.assertGreaterEqual(moved_out, 7)

    def test_every_count_outside_an_outcome_is_written_with_its_reason(self):
        calls = _parser_calls({"count_nonevent", "count_skip"})
        self.assertGreaterEqual(len(calls), 2)
        for rel, line, call in calls:
            self.assertIn("money_ok", [k.arg for k in call.keywords], f"{rel}:{line}")

    def test_the_reasons_are_text_not_blank(self):
        # (a reason given as a name is a module constant of text)
        for rel, line, call in _parser_calls({"recount", "count_nonevent", "count_skip"}):
            target = call.args[0] if getattr(call.func, "attr", "") == "recount" else call
            for k in getattr(target, "keywords", ()):
                if k.arg == "money_ok" and isinstance(k.value, ast.Constant):
                    self.assertTrue(str(k.value.value).strip(), f"{rel}:{line}")


if __name__ == "__main__":
    unittest.main()
