"""UNBOOKED rows named by a key, booked by hand with it (backlog TJ-5652).

An UNBOOKED line said "Book it in a .tt file", and once the row was booked
the next run said the same: the console, `tjs run --strict`, the checklist's
run-clean step and close-year's open problems all still counted it. Every
UNBOOKED line now names its row by a key, first (`[row=FILE:LINE:HASH]`: the
export as the run shows it, the row's line, a hash of the row's cells;
lib/brokerages/base `row_key`), and the .tt line that books the row carries
it (`row=<key>`): the row is then booked by hand, out of every count, and
listed once in the files (`note: booked by hand (row=...)`, lib/booked_rows).
A key matches on its file and hash, never its line: a row that moves or a
file saved again with CRLF line ends keeps its key, an edited row does not.
A key that names no UNBOOKED row of the run, and two lines that book one
row, stop the run as a malformed .tt line does (exit 1).

The lines written outside the parsers name their rows too (backlog
TJ-5663): a Questrade distribution chain the corporate-action stage cannot
book, a spin-off's cash in lieu, a crypto send the run cannot price. A Kraken
ledger row with an amount and a fee is one line naming both, and every
count goes by key (base `count_unbooked`). Each row's line says its facts
(its date, what it moves) first; what to do is said once per file
(`note: book by hand (<file>): ...`).

All data synthetic: account 99900099, made-up tickers SAMPLX, ZZQ and the
SPN* spin-off children, made-up Kraken txids, the demo project's made-up
files.
"""
import csv
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import _hermetic  # (a synthetic HOME, offline: tests/_hermetic)
import _paths
from _support.qt_parse import QH, qrow
from taxjson.lib import booked_rows as BR
from taxjson.lib import tt_format as TT
from taxjson.lib.brokerages.base import (count_unbooked, row_cells, row_content_hash,
                                         row_key, row_key_parts, row_token,
                                         unbooked_line_key)
from taxjson.lib.brokerages.coinbase import CoinbaseBrokerage
from taxjson.lib.brokerages.questrade import QuestradeBrokerage
from taxjson.lib.cash_lines import CashLineError, parse_line as cash_line
from taxjson.lib.dispatch import python_module_argv
from taxjson.lib.sum_lines import passed_line

_ACCT = "99900099"
_BUY = qrow(td="2025-01-15", action="Buy", sym="SAMPLX.TO", desc="SAMPLX CORP",
            qty="100", price="10.00", gross="-1000.00", comm="-9.95", net="-1009.95",
            acct=_ACCT, act="Trades", atype="Individual")
_SELL = qrow(td="2025-06-20", action="Sell", sym="SAMPLX.TO", desc="SAMPLX CORP",
             qty="-100", price="15.00", gross="1500.00", comm="-9.95", net="1490.05",
             acct=_ACCT, act="Trades", atype="Individual")
_DEP = qrow(td="2025-01-10", action="DEP", sym="", desc="DEPOSIT", qty="0", price="0.00",
            gross="0.00", comm="0.00", net="2000.00", acct=_ACCT, act="Deposits",
            atype="Individual")
# The backlog's repro: an unknown action, Quantity 0, Net Amount 125.00.
_MYSTERY = qrow(td="2025-05-01", action="ZZX", sym="", desc="MYSTERY CREDIT", qty="0",
                price="0", gross="0", comm="0", net="125.00", acct=_ACCT, act="Other",
                atype="Individual")
_CB_HEAD = ("ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
            "Price at Transaction,Subtotal,Total (inclusive of fees and/or spread),"
            "Fees and/or Spread,Notes\n")
_CB_BUY = ("cb1,2025-06-01 12:00:00 UTC,Buy,SOL,2,CAD,$200.00,$400.00,$402.00,$2.00,"
           "Bought 2 SOL\n")
_CB_AIRDROP = ("cb2,2025-06-03 12:00:00 UTC,Airdrop,ETH,0.1,CAD,$3400.00,$340.00,$340.00,"
               "$0.00,\n")
_CB_EARLIER = ("cb0,2025-05-01 12:00:00 UTC,Buy,SOL,1,CAD,$190.00,$190.00,$191.00,$1.00,"
               "Bought 1 SOL\n")


def _keys(text):
    """The keys the UNBOOKED lines of `text` name, in order (None for a
    line that names no row): base `unbooked_line_key`, the run's reader."""
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("warning: UNBOOKED:"):
            k = unbooked_line_key(ln)
            out.append(None if k is None else k[0])
    return out


def _parse(parser, path):
    err = io.StringIO()
    with redirect_stderr(err):
        parser.parse_file(path)
    return err.getvalue()


def _key_of(path, line):
    """The key of `path`'s line `line` (1-based, the header line 1), as
    a parser reads its cells."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return row_key(path, line, rows[line - 1])


class TestRowKey(unittest.TestCase):
    """base `row_key`: FILE:LINE:HASH, matched on the file and the hash."""

    CELLS = ["2025-05-01 12:00:00 AM", "ZZX", "", "MYSTERY CREDIT", "0", "125.00", "CAD"]

    def test_the_line_is_for_the_reader(self):
        a, b = row_key("/x/export.csv", 3, self.CELLS), row_key("/x/export.csv", 9, self.CELLS)
        self.assertEqual(row_key_parts(a)[::2], row_key_parts(b)[::2])
        self.assertEqual((row_key_parts(a)[1], row_key_parts(b)[1]), (3, 9))
        self.assertRegex(a, r"^export\.csv:3:[0-9a-f]{16}$")

    def test_a_resaved_row_keeps_its_hash(self):
        # Line ends inside a cell, the white space around a cell, empty
        # cells at the end (a trailing comma), a reader's dict and None.
        resaved = [" 2025-05-01 12:00:00 AM", "ZZX ", "", "MYSTERY CREDIT", "0", "125.00",
                   "CAD", "", ""]
        as_dict = dict(zip("abcdefg", self.CELLS), h=None)
        self.assertEqual(row_content_hash(resaved), row_content_hash(self.CELLS))
        self.assertEqual(row_content_hash(as_dict), row_content_hash(self.CELLS))
        self.assertEqual(row_cells(["a\r\nb", "c\rd "]), ["a\nb", "c\nd"])

    def test_an_edited_row_has_another_hash(self):
        base = row_content_hash(self.CELLS)
        for i, new in ((5, "126.00"), (0, "2025-05-02 12:00:00 AM"), (1, "ZZY")):
            cells = list(self.CELLS)
            cells[i] = new
            with self.subTest(cell=i):
                self.assertNotEqual(row_content_hash(cells), base)

    def test_a_repeated_row_is_its_own(self):
        self.assertNotEqual(row_content_hash(self.CELLS, 2), row_content_hash(self.CELLS))

    def test_the_file_as_diagnostics_show_it(self):
        key = row_key("/x/activity_99900099.csv", 4, self.CELLS)
        self.assertTrue(key.startswith("activity_99***.csv:4:"), key)
        self.assertEqual(row_token("questrade (1).csv:4:0a1b2c3d4e5f6a7b"),
                         'row="questrade (1).csv:4:0a1b2c3d4e5f6a7b"')
        self.assertEqual(row_token("export.csv:4:0a1b2c3d4e5f6a7b"), "row=export.csv:4:0a1b2c3d4e5f6a7b")
        for bad in ("export.csv:4", "export.csv:0:0a1b2c3d4e5f6a7b", "export.csv:4:0A1B2C3D4E5F6A7B", ""):
            self.assertIsNone(row_key_parts(bad), bad)


class TestParsersNameTheRow(unittest.TestCase):
    """The UNBOOKED line names its row first; the key holds when the row
    moves and when the export is saved again with CRLF line ends."""

    def _check(self, parser_cls, name, head, rows, line, before, edit):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / name
            f.write_text(head + "".join(rows), encoding="utf-8")
            [key] = _keys(_parse(parser_cls(), f))
            self.assertEqual(key, _key_of(f, line))
            # Another row before it: the line moves, the hash stays.
            f.write_text(head + before + "".join(rows), encoding="utf-8")
            [moved] = _keys(_parse(parser_cls(), f))
            self.assertEqual(row_key_parts(moved),
                             (name, line + 1, row_key_parts(key)[2]))
            # Saved again with CRLF line ends: the same key.
            f.write_bytes((head + "".join(rows)).replace("\n", "\r\n").encode("utf-8"))
            [crlf] = _keys(_parse(parser_cls(), f))
            self.assertEqual(crlf, key)
            # The amount edited: another key.
            f.write_text(head + "".join(rows).replace(*edit), encoding="utf-8")
            [edited] = _keys(_parse(parser_cls(), f))
            self.assertNotEqual(row_key_parts(edited)[2], row_key_parts(key)[2])
            return key

    def test_questrade(self):
        key = self._check(QuestradeBrokerage, "export.csv", QH, [_BUY, _MYSTERY], 3, _DEP,
                          (",125.00,", ",126.00,"))
        self.assertRegex(key, r"^export\.csv:3:[0-9a-f]{16}$")

    def test_coinbase(self):
        # (A crypto export's UTC stamps need a named zone outside a project.)
        with mock.patch.dict(os.environ, {"TAXJSON_LOCAL_TZ": "America/Toronto"}):
            key = self._check(CoinbaseBrokerage, "cb_2025.csv", _CB_HEAD,
                              [_CB_BUY, _CB_AIRDROP], 3, _CB_EARLIER,
                              ("2025-06-03", "2025-06-04"))
        self.assertRegex(key, r"^cb_2025\.csv:3:[0-9a-f]{16}$")


class TestTtRowKey(unittest.TestCase):
    """The .tt token: `row=<key>` on the row line that books the row."""

    LINE = "INTEREST 2025-05-01 10:00:00 CAD 125.00"
    KEY = "export.csv:3:0a1b2c3d4e5f6a7b"

    def test_bare_quoted_and_after_a_comment(self):
        self.assertEqual(TT.row_key_of(f"{self.LINE} row={self.KEY}")[1], self.KEY)
        self.assertEqual(TT.row_key_of(f'{self.LINE} row="my \\"q\\" (1).csv:3:0a1b2c3d4e5f6a7b"')[1],
                         'my "q" (1).csv:3:0a1b2c3d4e5f6a7b')
        self.assertIsNone(TT.row_key_of(f"{self.LINE}  # row={self.KEY}")[1])

    def test_refused_forms(self):
        with self.assertRaisesRegex(ValueError, "row= is given twice"):
            TT.row_key_of(f"{self.LINE} row={self.KEY} row={self.KEY}", "m.tt:1")
        with self.assertRaisesRegex(ValueError, r"m\.tt:1: .*row='export\.csv:3' is not an "
                                                r"UNBOOKED row's key"):
            TT.parse_tt_line(f"{self.LINE} row=export.csv:3", "a", source="m.tt:1")

    def test_the_key_is_no_part_of_the_row(self):
        plain = TT.parse_tt_line(self.LINE, "a", source="m.tt:1")
        keyed = TT.parse_tt_line(f"{self.LINE} row={self.KEY}  # booked", "a",
                                 source="m.tt:1")
        self.assertEqual(plain, keyed)

    def test_a_cashmove_line_takes_no_unbooked_key(self):
        with self.assertRaisesRegex(CashLineError, "is an UNBOOKED row's key"):
            cash_line(f"CASHMOVE 2025-03-03 CAD 125.00 spot row={self.KEY}", "m.tt:1")


class TestBookedRows(unittest.TestCase):
    """lib/booked_rows: the bookings read, the .diag rewritten, matched."""

    def _tt(self, td, name, text):
        p = Path(td) / name
        p.write_text(text, encoding="utf-8")
        return p

    def test_read_bookings(self):
        with tempfile.TemporaryDirectory() as td:
            a = self._tt(td, "manual.tt",
                         "INTEREST 2025-05-01 10:00:00 CAD 125.00 row=export.csv:3:0a1b2c3d4e5f6a7b\n"
                         "CASHMOVE 2025-03-03 CAD 125.00 spot row=export.csv:4\n"
                         "FEE 2025-05-02 10:00:00 CAD 1.00 row=export.csv:9:0000000000000000\n")
            got = BR.read_bookings([a], "margin")
        self.assertEqual([(b.file, b.line, b.hash, b.where) for b in got],
                         [("export.csv", 3, "0a1b2c3d4e5f6a7b", "inputs/margin/manual.tt:1"),
                          ("export.csv", 9, "0000000000000000", "inputs/margin/manual.tt:3")])

    def test_two_lines_that_book_one_row(self):
        # One row is its file and its hash: the line may have moved (TJ-6004).
        with tempfile.TemporaryDirectory() as td:
            a = self._tt(td, "a.tt", "FEE 2025-05-02 10:00:00 CAD 1.00 row=x.csv:3:0a1b2c3d4e5f6a7b\n")
            b = self._tt(td, "b.tt", "FEE 2025-05-02 10:00:00 CAD 1.00 row=x.csv:7:0a1b2c3d4e5f6a7b\n")
            with self.assertRaises(BR.BookedRowError) as cm:
                BR.read_bookings([a, b], "margin")
        self.assertIn("inputs/margin/a.tt:1 and inputs/margin/b.tt:1 book the same UNBOOKED row",
                      str(cm.exception))

    def test_one_hash_in_two_files_is_two_rows_unless_copies(self):
        # Another export's row with the hash is that row's copy only where
        # the dedup reads the two exports as copies (TJ-6004).
        with tempfile.TemporaryDirectory() as td:
            a = self._tt(td, "a.tt", "FEE 2025-05-02 10:00:00 CAD 1.00 row=x.csv:3:0a1b2c3d4e5f6a7b\n")
            b = self._tt(td, "b.tt", "FEE 2025-05-02 10:00:00 CAD 1.00 row=y.csv:7:0a1b2c3d4e5f6a7b\n")
            got = BR.read_bookings([a, b], "margin")
        diag = ("warning: UNBOOKED: [row=x.csv:3:0a1b2c3d4e5f6a7b] x.csv line 3: one\n"
                "warning: UNBOOKED: [row=y.csv:7:0a1b2c3d4e5f6a7b] y.csv line 7: two\n")
        new = BR.booked_text(diag, got, lambda f, g: ("", ""))
        self.assertEqual([ln.split(" at ")[1].split(")")[0] for ln in new.splitlines()],
                         ["inputs/margin/a.tt:1", "inputs/margin/b.tt:1"])
        with self.assertRaises(BR.BookedRowError) as cm:
            BR.booked_text(diag, got, lambda f, g: (BR.PAIR_COPY, ""))
        self.assertIn("inputs/margin/a.tt:1 and inputs/margin/b.tt:1 book the same UNBOOKED row",
                      str(cm.exception))

    def test_booked_text_matched_and_unmatched(self):
        own = BR.Booking("export.csv:3:0a1b2c3d4e5f6a7b", "export.csv", 3, "0a1b2c3d4e5f6a7b",
                         "inputs/margin/manual.tt:1")
        gone = BR.Booking("export.csv:5:0000000000000000", "export.csv", 5, "0000000000000000",
                          "inputs/margin/manual.tt:2")
        diag = ("note: read\n"
                "warning: UNBOOKED: [row=export.csv:4:0a1b2c3d4e5f6a7b] export.csv line 4: moved\n"
                "warning: UNBOOKED: [row=old.csv:9:0a1b2c3d4e5f6a7b] old.csv line 9: a copy\n"
                "warning: UNBOOKED: [row=export.csv:6:ffffffffffffffff] export.csv line 6: other\n")
        # Not copies (or no dedup to ask): old.csv's row is a row of its own.
        for copies in (None, lambda f, g: ("", "")):
            self.assertEqual(BR.booked_text(diag, [own, gone], copies).splitlines()[2],
                             diag.splitlines()[2])
        new = BR.booked_text(diag, [own, gone], lambda f, g: (
            BR.PAIR_COPY if {f, g} == {"export.csv", "old.csv"} else "", ""))
        self.assertEqual(new.splitlines(), [
            "note: read",
            "note: booked by hand (row=export.csv:4:0a1b2c3d4e5f6a7b at inputs/margin/manual.tt:1): "
            "export.csv line 4: moved",
            "note: booked by hand (row=old.csv:9:0a1b2c3d4e5f6a7b at inputs/margin/manual.tt:1, the "
            "same row as row=export.csv:3:0a1b2c3d4e5f6a7b): old.csv line 9: a copy",
            "warning: UNBOOKED: [row=export.csv:6:ffffffffffffffff] export.csv line 6: other"])
        with tempfile.TemporaryDirectory() as td:
            d = self._tt(td, "m.json.diag", new)
            matched = BR.matched_in([d, Path(td) / "missing.diag"])
        self.assertEqual(BR.unmatched([own, gone], matched), [gone])
        # The copy alone books nothing: the booking's own row must be there.
        self.assertIsNone(BR.booked_text(diag.splitlines()[2] + "\n", [own],
                                         lambda f, g: (BR.PAIR_COPY, "")))


def _tjs(*args, cwd=None):
    env = _hermetic.environ(TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0", NO_COLOR="1",
                            PYTHONPATH=str(_paths.REPO / "src"))
    return subprocess.run(python_module_argv("taxjson.bin.taxjson_run", list(map(str, args))),
                          cwd=cwd or _paths.REPO, capture_output=True, text=True, env=env,
                          stdin=subprocess.DEVNULL, check=False)


def _out(r):
    return r.stdout + r.stderr


class TestConsoleCapsTheRows(unittest.TestCase):
    """The run's console shows UNBOOKED_CONSOLE_ROWS keyed rows of an export
    and one line for the rest (the review of TJ-5652: an export of 300
    such rows was 300 console lines); the .diag keeps every row."""

    def _echo(self, diag_lines):
        import contextlib
        from taxjson.pipeline.diagnostics import echo_parse_stats
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "work"
            work.mkdir()
            out = work / "crypto.json"
            (work / "crypto.json.diag").write_text("\n".join(diag_lines) + "\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                echo_parse_stats(out, [])
        return buf.getvalue()

    def test_three_rows_then_one_line_per_export(self):
        many = [f"warning: UNBOOKED: [row=cb.csv:{n}:{n:016x}] Coinbase cb.csv line {n}: "
                f"a row of type 'Mystery' the parser does not book" for n in range(2, 9)]
        few = [f"warning: UNBOOKED: [row=kr.csv:{n}:{n:016x}] Kraken kr.csv line {n}: x"
               for n in (4, 5)]
        got = self._echo(many + few + ["warning: UNBOOKED: an unkeyed line"])
        rows = [ln for ln in got.splitlines() if "UNBOOKED" in ln]
        self.assertEqual(sum("[row=cb.csv:" in ln for ln in rows), 3, got)
        self.assertEqual(sum("[row=kr.csv:" in ln for ln in rows), 2, got)
        self.assertIn("cb.csv: 4 more row(s) NOT in the books, 7 in all; "
                      "work/crypto.json.diag lists each with its row= key", got)
        self.assertNotIn("kr.csv: ", got.replace("[row=kr.csv:", ""))
        self.assertIn("an unkeyed line", got)

    def test_three_rows_alone_are_all_shown(self):
        rows = [f"warning: UNBOOKED: [row=cb.csv:{n}:{n:016x}] r{n}" for n in (2, 3, 4)]
        got = self._echo(rows)
        self.assertEqual([ln for ln in got.splitlines() if "UNBOOKED" in ln and "more row" in ln],
                         [])
        for n in (2, 3, 4):
            self.assertIn(f"r{n}", got)


class TestRunBooksTheRow(unittest.TestCase):
    """`tjs run` on a project of a Questrade and a Coinbase account."""

    CONFIG = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'local_timezone = "America/Toronto"\nsource_currencies = []\n\n[accounts.margin]\ntype = "taxable"\n\n'
              '[accounts.crypto]\ntype = "taxable"\ncrypto = true\n')

    def _project(self, td):
        root = Path(td)
        (root / "taxjson.toml").write_text(self.CONFIG, encoding="utf-8")
        for acct, name, text in (
                ("margin", "questrade_2025.csv", QH + _DEP + _BUY + _SELL + _MYSTERY),
                ("crypto", "coinbase_2025.csv", _CB_HEAD + _CB_BUY + _CB_AIRDROP)):
            (root / "inputs" / acct).mkdir(parents=True)
            (root / "inputs" / acct / name).write_text(text, encoding="utf-8")
        qt = _key_of(root / "inputs" / "margin" / "questrade_2025.csv", 5)
        cb = _key_of(root / "inputs" / "crypto" / "coinbase_2025.csv", 3)
        return root, qt, cb

    def _book(self, root, acct, *lines):
        (root / "inputs" / acct / "manual.tt").write_text("".join(f"{ln}\n" for ln in lines),
                                                          encoding="utf-8")

    def test_booked_rows_pass_strict(self):
        with tempfile.TemporaryDirectory() as td:
            root, qt, cb = self._project(td)
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(qt, _keys(_out(r)))
            self.assertIn("UNBOOKED", r.stderr)
            self._book(root, "margin", f"INTEREST 2025-05-01 10:00:00 CAD 125.00 row={qt}")
            self._book(root, "crypto",
                       f"BUYSELL 2025-06-03 12:00:00 ETH 0.1 CAD 3400 340 0 row={cb}  # airdrop")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertNotIn("UNBOOKED", _out(r))
            diags = "".join(p.read_text() for p in (root / "work").glob("*.diag"))
            self.assertIn(f"note: booked by hand (row={qt} at inputs/margin/manual.tt:1): "
                          f"2025-05-01 action 'ZZX' carries 125.00 CAD", diags)
            self.assertIn(f"note: booked by hand (row={cb} at inputs/crypto/manual.tt:1): "
                          f"2025-06-03 Airdrop 0.1 ETH: a Coinbase row", diags)
            # Each file's advice is gone with its last UNBOOKED row.
            self.assertNotIn("note: book by hand (", diags)
            self.assertEqual(diags.count("booked by hand"), 2)
            self.assertIn(f"booked by hand (row={qt}", (root / "reports" / "margin.sum").read_text())
            c = _tjs("-C", root, "checklist", "--run", "--only", "run-clean")
            self.assertRegex(c.stdout, r"\[x\]\s+\d+\. run-clean")

    def test_a_key_with_no_row_stops_the_run(self):
        with tempfile.TemporaryDirectory() as td:
            root, qt, _cb = self._project(td)
            stale = qt[:-16] + "0a1b2c3d4e5f6a7b"
            self._book(root, "margin", "# booked by hand",
                       f"INTEREST 2025-05-01 10:00:00 CAD 125.00 row={stale}")
            r = _tjs("-C", root, "run", "--no-input")
        self.assertEqual(r.returncode, 1, _out(r))
        self.assertIn(f"inputs/margin/manual.tt:2: row={stale} names no UNBOOKED row of "
                      f"this run", r.stderr)
        self.assertIn("The export's row changed or is gone", r.stderr)
        self.assertIn(qt, _out(r))              # its UNBOOKED line still names the row

    def test_two_lines_that_book_one_row(self):
        with tempfile.TemporaryDirectory() as td:
            root, qt, _cb = self._project(td)
            self._book(root, "margin", f"INTEREST 2025-05-01 10:00:00 CAD 125.00 row={qt}",
                       f"INTEREST 2025-05-01 10:00:00 CAD 125.00 row={qt}")
            r = _tjs("-C", root, "run", "--no-input")
        self.assertEqual(r.returncode, 1, _out(r))
        self.assertIn("inputs/margin/manual.tt:1 and inputs/margin/manual.tt:2 book the same "
                      "UNBOOKED row", r.stderr)


class TestDemoProject(unittest.TestCase):
    """The backlog's repro on `tjs init --demo`: a made-up Questrade row of
    an unknown action (Quantity 0, Net Amount 125.00) and a Coinbase
    airdrop. (The demo stops `--strict` on its own margin short, by
    design: the checklist's run-clean step is checked here, `--strict`
    above.)"""

    QT_ROW = ("2024-06-03,2024-06-03,ZZX,,MYSTERY CREDIT,0,0,0,0,125.00,CAD,Other,"
              f"{_ACCT},Margin\n")
    CB_ROW = ("CB-DEMO-0099,2024-06-03 12:00:00 UTC,Airdrop,ETH,0.10000000,CAD,4600.00,"
              "460.00,460.00,0.00,Made-up airdrop\n")

    @staticmethod
    def _append(path, row):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.rstrip("\n") + "\n" + row, encoding="utf-8")
        return len(path.read_text(encoding="utf-8").splitlines())

    def test_the_backlog_repro(self):
        with tempfile.TemporaryDirectory() as td:
            top = Path(td) / "demo"
            r = _tjs("init", "--demo", top)
            self.assertEqual(r.returncode, 0, _out(r))
            root, inputs = top / "2024", top / "inputs"
            qt_csv = inputs / "questrade" / "questrade_demo.csv"
            cb_csv = inputs / "crypto" / "coinbase_demo.csv"
            qt = _key_of(qt_csv, self._append(qt_csv, self.QT_ROW))
            cb = _key_of(cb_csv, self._append(cb_csv, self.CB_ROW))

            # The UNBOOKED lines name the rows.
            r = _tjs("-C", root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertEqual(sorted(_keys(_out(r))), sorted([qt, cb]))

            # Booked by hand with the keys: out of the count, in the files.
            (inputs / "questrade" / "manual.tt").write_text(
                f"INTEREST 2024-06-03 10:00:00 CAD 125.00 row={qt}\n", encoding="utf-8")
            (inputs / "crypto" / "manual.tt").write_text(
                f"BUYSELL 2024-06-03 12:00:00 ETH 0.1 CAD 4600 460 0 row={cb}\n",
                encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertNotIn("UNBOOKED", _out(r))
            sums = "".join(p.read_text() for p in (root / "reports").glob("*.sum"))
            self.assertIn(f"booked by hand (row={qt} at inputs/questrade/manual.tt:1)", sums)
            self.assertIn(f"booked by hand (row={cb} at inputs/crypto/manual.tt:1)", sums)
            c = _tjs("-C", root, "checklist", "--run", "--only", "run-clean")
            self.assertRegex(c.stdout, r"\[x\]\s+\d+\. run-clean")

            # The export's row edited: UNBOOKED again, and the key refused.
            qt_csv.write_text(qt_csv.read_text(encoding="utf-8").replace(
                ",125.00,CAD,Other,", ",126.00,CAD,Other,"), encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input")
            self.assertEqual(r.returncode, 1, _out(r))
            [new] = _keys(_out(r))
            self.assertNotEqual(new, qt)
            self.assertEqual(row_key_parts(new)[:2], row_key_parts(qt)[:2])
            self.assertIn(f"inputs/questrade/manual.tt:1: row={qt} names no UNBOOKED row of "
                          f"this run", r.stderr)


# A Kraken ledger with no trades export: an instant buy, an Earn wallet
# move that paid a fee in the coin, and a row of a type the parser does
# not book that moves both an amount and a fee (made-up txids).
_KR_LEDGER = ("txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"
              "LA1AAA,RA1,2025-01-15 15:00:00,spend,,currency,ZCAD,spot,-1500,0,0\n"
              "LA2AAA,RA1,2025-01-15 15:00:00,receive,,currency,XETH,spot,0.5,0,0.5\n"
              "LB1BBB,RB1,2025-02-01 12:00:00,earn,allocation,currency,ETH,spot,-0.2,"
              "0.001,0.299\n"
              "LC1CCC,RC1,2025-03-01 12:00:00,adjustment,,currency,ETH,spot,0.1,0.002,"
              "0.397\n")


def _unbooked(text):
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("warning: UNBOOKED:")]


def _advice(text):
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("note: book by hand (")]


class TestKrakenRowAndItsFee(unittest.TestCase):
    """A Kraken ledger row and its fee: one key, one line naming both, its
    date and what it moves before why; what to do once per file; one
    booking clears it, and every count goes by key."""

    def _parse(self):
        from _support.kraken_ledger import _parse
        with mock.patch.dict(os.environ, {"TAXJSON_LOCAL_TZ": "UTC"}):
            return _parse({"kr_ledgers.csv": _KR_LEDGER}, "kr_ledgers.csv")[1]

    def test_one_line_a_row(self):
        err = self._parse()
        rows = list(csv.reader(io.StringIO(_KR_LEDGER)))
        want = [row_key("kr_ledgers.csv", n, rows[n - 1]) for n in (4, 5)]
        self.assertEqual(_keys(err), want)
        fee_only, both = _unbooked(err)
        self.assertIn("] 2025-02-01 earn/allocation fee 0.001 ETH: ", fee_only)
        self.assertIn("] 2025-03-01 adjustment 0.1 ETH, fee 0.002 ETH: ", both)
        for ln in (fee_only, both):
            # The facts before the headline's cut; no advice on the row.
            self.assertLess(ln.index(" ETH"), ln.index(" — "))
            self.assertNotIn(".tt", ln)
        [advice] = _advice(err)
        self.assertTrue(advice.startswith("note: book by hand (kr_ledgers.csv): "), advice)
        self.assertIn("row= key", advice)
        self.assertEqual(count_unbooked(err.splitlines()), 2)

    def test_a_booking_clears_its_row_and_the_advice_goes_with_the_last(self):
        err = self._parse()
        k4, k5 = _keys(err)
        one = BR.Booking(k4, *row_key_parts(k4), "inputs/crypto/manual.tt:1")
        two = BR.Booking(k5, *row_key_parts(k5), "inputs/crypto/manual.tt:2")
        half = BR.booked_text(err, [one])
        self.assertEqual(_keys(half), [k5])
        self.assertEqual(count_unbooked(half.splitlines()), 1)
        self.assertEqual(len(_advice(half)), 1)
        done = BR.booked_text(err, [one, two])
        self.assertEqual(_keys(done), [])
        self.assertEqual(_advice(done), [])
        self.assertEqual(count_unbooked(done.splitlines()), 0)
        self.assertEqual(done.count("note: booked by hand (row="), 2)


class TestOneCountByKey(unittest.TestCase):
    """The run's readers count UNBOOKED rows through one prefix and one
    counter (protocol UNBOOKED_PREFIX, base `count_unbooked`): `run
    --strict` (diagnostics `unbooked_lines`), the checklist's run-clean
    step and close-year (cli/common `_run_state_problems`, run-clean's
    problems) each count a row by its key, however many lines name it."""

    KEY = "kr_ledgers.csv:5:0a1b2c3d4e5f6a7b"
    LINES = [f"warning: UNBOOKED: [row={KEY}] 2025-03-01 adjustment 0.1 ETH: first",
             f"  warning: UNBOOKED: [row={KEY}] 2025-03-01 adjustment 0.1 ETH: again",
             "warning: UNBOOKED: Kraken ledger kr_ledgers.csv: 2 trade row(s) not covered",
             "note: booked by hand (row=kr_ledgers.csv:4:0000000000000000 at inputs/crypto/m.tt:1): x"]

    def test_one_constant(self):
        from taxjson.lib import checklist
        from taxjson.lib.brokerages import base, ib_extractor
        from taxjson.parsers import protocol
        from taxjson.pipeline import diagnostics
        for mod in (base, diagnostics, ib_extractor):
            self.assertIs(mod.UNBOOKED_PREFIX, protocol.UNBOOKED_PREFIX, mod.__name__)
        self.assertIs(checklist.count_unbooked, count_unbooked)
        self.assertEqual(count_unbooked(self.LINES), 2)

    def test_strict_checklist_and_close_year(self):
        from _support.filing_checklist_run_project import CFG, _ctx, _project
        from taxjson.cli import books_checks as cli_checks
        from taxjson.lib import checklist as cl
        from taxjson.pipeline.diagnostics import unbooked_lines
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _project(root)
            cl.record_input_fingerprint(root, CFG)
            self.assertEqual(cl.d_run_clean(_ctx(root, {})).status, "done")
            (root / "reports" / "crypto.sum").write_text(
                "DIAGNOSTICS\n" + passed_line("crypto_base.json", 2) + "\n"
                + "\n".join(self.LINES) + "\n")
            got = cl.d_run_clean(_ctx(root, {}))
            self.assertEqual(got.status, "attention")
            self.assertIn("2 UNBOOKED event(s) in reports/crypto.sum", got.detail)
            probs = cli_checks._run_state_problems(root, CFG)
            self.assertTrue(any("2 UNBOOKED event(s)" in p for p in probs), probs)
            # --strict: the parse's .diag, before and after the row is booked.
            out = root / "work" / "crypto_kraken.json"
            diag = out.with_name(out.name + ".diag")
            diag.write_text("\n".join(ln.strip() for ln in self.LINES[:2]) + "\n")
            self.assertEqual(len(unbooked_lines(out)), 2)
            booking = BR.Booking(self.KEY, *row_key_parts(self.KEY), "inputs/crypto/m.tt:2")
            diag.write_text(BR.booked_text(diag.read_text(), [booking]))
            self.assertEqual(unbooked_lines(out), [])


class TestQuestradeChainByKey(unittest.TestCase):
    """The corporate-action stage's Questrade distribution chain that nets
    a removal: named by its first row's key, said once (by the export that
    holds that row), booked by a .tt line carrying it."""

    def _rows(self):
        from _support.qt_disposals import qt_dis
        return (qt_dis("SPNA", 10) + qt_dis("SPNW", 5, "SPNW WT")
                + qt_dis("SPNX", -20, "SPNX WT"))

    def _corp(self, path, others=None):
        from taxjson.lib import corp_actions as CA
        err = io.StringIO()
        with redirect_stderr(err):
            evs = CA.parse_questrade_corporate_actions(path, "margin", context_files=others)
        return evs, err.getvalue()

    def test_the_chain_is_named_once(self):
        from _support.qt_disposals import QT_BUY
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "qt_a.csv", Path(td) / "qt_b.csv"
            a.write_text(QH + QT_BUY + self._rows(), encoding="utf-8")
            # An overlapping later download: the same chain, other lines.
            b.write_text(QH + self._rows() + _DEP, encoding="utf-8")
            evs, err_a = self._corp(a, [a, b])
            _evs, err_b = self._corp(b, [a, b])
            rows = list(csv.reader(io.StringIO(self._rows())))
        self.assertEqual(evs, [])
        [key] = _keys(err_a)
        self.assertEqual(_keys(err_b), [])
        self.assertEqual(row_key_parts(key)[:2], ("qt_a.csv", 3))
        [line] = _unbooked(err_a)
        # The date and the chain's units first; the advice after the cut.
        self.assertIn("] 2025-08-25 Questrade DIS chain (SPNA, SPNW, SPNX) nets -5 units: ", line)
        self.assertLess(line.index("nets -5"), line.index(" — "))
        # Its hash is over the chain's rows: another chain, another key.
        self.assertNotEqual(row_key_parts(key)[2], row_content_hash(rows[0]))

    def test_booked_by_key_passes_strict(self):
        from _support.qt_disposals import QT_BUY
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
                'local_timezone = "America/Toronto"\nsource_currencies = []\n\n'
                '[accounts.margin]\ntype = "taxable"\n', encoding="utf-8")
            acct = root / "inputs" / "margin"
            acct.mkdir(parents=True)
            (acct / "qt.csv").write_text(QH + QT_BUY + self._rows(), encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("corporate actions hold event(s) taxjson could not book", r.stderr)
            [key] = [k for k in _keys(_out(r)) if k]
            self.assertEqual(row_key_parts(key)[:2], ("qt.csv", 3))
            (acct / "manual.tt").write_text(
                f"BUYSELL 2025-08-25 12:00:00 SPNA.TO 10 CAD 0 0 0 row={key}\n", encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertNotIn("UNBOOKED", _out(r))
            corp = (root / "work" / "margin_questrade_corp.json.diag").read_text()
            self.assertIn(f"note: booked by hand (row={key} at inputs/margin/manual.tt:1): "
                          f"2025-08-25 Questrade DIS chain", corp)
            # The chain edited (another removal): the key matches no row.
            (acct / "qt.csv").write_text(QH + QT_BUY + self._rows().replace(",-20,", ",-21,"),
                                         encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input")
            self.assertEqual(r.returncode, 1, _out(r))
            self.assertIn(f"inputs/margin/manual.tt:1: row={key} names no UNBOOKED row of "
                          f"this run", r.stderr)


class TestKrakenRunBooksByKey(unittest.TestCase):
    """`tjs run --strict` on the Kraken ledger: refused until each row is
    booked by its key, then clean; the checklist's run-clean step too."""

    def test_booked_rows_pass_strict(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
                'local_timezone = "America/Toronto"\nsource_currencies = []\n\n'
                '[accounts.crypto]\ntype = "taxable"\ncrypto = true\n', encoding="utf-8")
            acct = root / "inputs" / "crypto"
            acct.mkdir(parents=True)
            (acct / "kr_ledgers.csv").write_text(_KR_LEDGER, encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertNotEqual(r.returncode, 0)
            k4, k5 = _keys(_out(r))
            self.assertEqual(len(_advice(_out(r))), 1, _out(r))
            (acct / "manual.tt").write_text(
                f"BUYSELL 2025-02-01 12:00:00 ETH -0.001 CAD 2900 2.90 0 row={k4}\n"
                f"BUYSELL 2025-03-01 12:00:00 ETH 0.098 CAD 3000 294 0 row={k5}\n",
                encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertNotIn("UNBOOKED", _out(r))
            self.assertEqual(_advice(_out(r)), [])
            sums = (root / "reports" / "crypto.sum").read_text()
            self.assertEqual(sums.count("booked by hand (row=kr_ledgers.csv:"), 2, sums)
            c = _tjs("-C", root, "checklist", "--run", "--only", "run-clean")
            self.assertRegex(c.stdout, r"\[x\]\s+\d+\. run-clean")


class TestCryptoSendByKey(unittest.TestCase):
    """A decided crypto send the run cannot price: its UNBOOKED line names
    the export row the send was read from, and a .tt line carrying the key
    books it (the crypto-sends stage, TJ-5663)."""

    KR = ("txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"
          "LA2AAA,RA2,2026-01-12 12:00:00,earn,reward,currency,ATOM,spot,5,0,5\n"
          "LC1CCC,RC1,2026-05-20 12:00:00,withdrawal,,currency,ATOM,spot,-2,0,3\n")

    def test_an_unpriced_send_booked_by_key(self):
        import json
        from _support.crypto_sends import _cli, _project
        with tempfile.TemporaryDirectory() as td:
            root, home = _project(td)
            acct = root / "inputs" / "crypto"
            (acct / "cb_2025.csv").unlink()
            (acct / "kr_ledgers.csv").write_text(self.KR)
            (home / ".crypto_price_cache.json").write_text(json.dumps({"ATOM-2026-01-12": 140.0}))
            r = _cli(root, home, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            doc = json.loads(_cli(root, home, "crypto-sends", "crypto", "--json").stdout)
            sid = doc["accounts"]["crypto"]["sends"][0]["id"]
            (acct / "sends.json").write_text(json.dumps({"sends": {sid: {"decision": "payment"}}}))
            s = _cli(root, home, "run", "--no-input", "--strict")
            self.assertNotEqual(s.returncode, 0)
            [key] = [k for k in _keys(s.stdout + s.stderr) if k]
            want = row_key("kr_ledgers.csv", 3, next(
                r for r in csv.reader(io.StringIO(self.KR)) if r[0] == "LC1CCC"))
            self.assertEqual(key, want)
            [line] = [ln for ln in _unbooked(s.stdout + s.stderr) if key in ln]
            # The facts right after the key (the review of TJ-5663).
            self.assertRegex(line, r"\] 2026-05-20 \S+ 2 ATOM sent \(payment kr-\S+\): no fair "
                                   r"value for it — ")
            (acct / "manual.tt").write_text(
                f"BUYSELL 2026-05-20 08:00:00 ATOM -2 CAD 20 40 0 row={key}\n")
            r = _cli(root, home, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])
            self.assertNotIn("UNBOOKED", r.stdout + r.stderr)
            diag = (root / "work" / "crypto_crypto_sends.diag").read_text()
            self.assertIn(f"note: booked by hand (row={key} at inputs/crypto/manual.tt:1)", diag)


class TestSpinoffCashInLieuByKey(unittest.TestCase):
    """A spin-off's cash in lieu no sale books (the corporate-action
    stage, an RBC cash-in-lieu row): named by the row's key, its date and
    cash first; a .tt sale of the fraction carrying the key is said as
    booked by hand, which the run's key check reads."""

    KEY = "rbc_99***.csv:9:0a1b2c3d4e5f6a7b"

    def _event(self):
        from taxjson.lib.corp_actions import CorporateAction
        return CorporateAction(
            date="2026-06-15", time="", action_type="spinoff", source_symbol="ZZP.TO",
            source_isin="", target_symbol="ZZS.TO", target_isin="", ratio_new=10.0,
            ratio_old=105.0, qty_disposed=0.0, qty_received=10.0, fmv=0.0, currency="CAD",
            target_currency="CAD", account="acct", event_id="spin-zzp-zzs-test",
            cash_in_lieu=12.0, cash_in_lieu_currency="CAD", cash_in_lieu_date="2026-06-18",
            cil_row_key=self.KEY)

    def _said(self, sales):
        from taxjson.lib.corp_actions import warn_unsold_spinoff_cil
        err = io.StringIO()
        with redirect_stderr(err), mock.patch("sys.stdout", err):
            warn_unsold_spinoff_cil(self._event(), "rollover_s_86_1", [], sales)
        return err.getvalue()

    def test_keyed_then_booked(self):
        from taxjson.lib.corp_actions import read_tt_sales
        said = self._said([])
        self.assertEqual(_keys(said), [self.KEY])
        [line] = _unbooked(said)
        self.assertIn("] 2026-06-18 spin-off ZZP.TO→ZZS.TO (on 2026-06-15) cash in lieu "
                      "12.00 CAD of a fractional share: NOT booked", line)
        with tempfile.TemporaryDirectory() as td:
            tt = Path(td) / "fraction.tt"
            tt.write_text("BUYSELL 2026-06-18 10:00:00 ZZS.TO 0.5 CAD 0 0\n"
                          f"BUYSELL 2026-06-18 10:00:01 ZZS.TO -0.5 CAD 24 12 row={self.KEY}\n")
            sales = read_tt_sales([tt])
            self.assertEqual(sales[0]["row"], self.KEY)
            booked = self._said(sales)
            self.assertNotIn("UNBOOKED", booked)
            self.assertTrue(booked.startswith(f"note: booked by hand (row={self.KEY} at "
                                              f"fraction.tt:2): spin-off ZZP.TO"), booked)
            d = Path(td) / "corp.json.diag"
            d.write_text(booked)
            self.assertEqual(BR.matched_in([d]), {("rbc_99***.csv", "0a1b2c3d4e5f6a7b")})
            # A sale in the window with no key: the note it always was.
            sales[0].pop("row")
            plain = self._said(sales)
        self.assertTrue(plain.startswith("note: spin-off ZZP.TO"), plain)


# An RBC export: 105 ZZP bought, a spin-off of 10 ZZS, and the cash paid
# for the fraction on a row that does not state its size (so the s.86.1
# rollover books no sale of it: the cash is UNBOOKED until a .tt line
# books it). Made-up tickers and account.
_RH = ('"Date","Activity","Symbol","Symbol Description","Quantity","Price",'
       '"Settlement Date","Account","Value","Currency","Description"\n')


def _rbc(day, act, sym, symdesc, qty, value, desc, price=""):
    cells = [day, act, sym, symdesc, qty, price, day, "99900001", value, "CAD", desc]
    return ",".join(f'"{c}"' for c in cells) + "\n"


_RBC_ROWS = (_rbc("2026-01-05", "Buy", "ZZP", "ZZP PARENT CORP", "105", "-1050",
                  "ZZP PARENT CORP", price="10")
             + _rbc("2026-06-15", "Reorganization", "ZZS", "ZZS SPINCO INC", "10", "0",
                    "DIS - ZZS SPINCO INC SPINOFF ON 105 SHS FROM SEC# X123456 ZZP PARENT "
                    "CORP REC 06/01/26 PAY 06/15/26"))
_RBC_CIL = _rbc("2026-06-18", "Reorganization", "ZZS", "ZZS SPINCO INC", "0", "12.00",
                "CIL - ZZS SPINCO INC CASH IN LIEU OF FRAC SHARES")
_FRAC_BUY = "BUYSELL 2026-06-18 10:00:00 ZZS.TO 0.5 CAD 0 0 0"
_FRAC_SELL = "BUYSELL 2026-06-18 10:00:01 ZZS.TO -0.5 CAD 24 12 0"


class TestRbcCashInLieuKeyFromTheExtractor(unittest.TestCase):
    """rbc_corp_actions: the spin-off's cash-in-lieu row key, and the same
    rows' key in an overlapping export."""

    def test_the_key_and_its_copies(self):
        from taxjson.lib.rbc_corp_actions import parse_rbc_corporate_actions
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "rbc_a.csv", Path(td) / "rbc_b.csv"
            a.write_text(_RH + _RBC_ROWS + _RBC_CIL, encoding="utf-8")
            # Another download: the same rows, the cash-in-lieu row first.
            b.write_text(_RH + _RBC_CIL + _RBC_ROWS, encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                [ev] = parse_rbc_corporate_actions(a, "margin", context_files=[a])
                [both] = parse_rbc_corporate_actions(a, "margin", context_files=[a, b])
            ka, kb = _key_of(a, 4), _key_of(b, 2)
        self.assertEqual(ev.cil_row_key, ka)
        self.assertEqual(ev.cil_row_copies, (ka,))
        self.assertEqual(both.cil_row_key, ka)
        self.assertEqual(sorted(both.cil_row_copies), sorted([ka, kb]))


class TestRbcCashInLieuBookedByAnyLine(unittest.TestCase):
    """The review of TJ-5663 (P2-1): an RBC spin-off's cash in lieu is
    booked by whichever .tt line of the account carries its row's key (the
    fraction's BUY, the second of two sales, a sale out of the window);
    an edit of the export's row prints the new key, which the old one's
    refusal asks for."""

    def _project(self, td):
        root = Path(td) / "proj"
        acct = root / "inputs" / "margin"
        acct.mkdir(parents=True)
        (root / "taxjson.toml").write_text(
            '[settings]\nyear = 2026\ncountry = "canada"\nprovince = "ON"\n'
            'base_currency = "CAD"\nsource_currencies = []\n'
            'local_timezone = "America/Toronto"\n\n[accounts.margin]\ntype = "taxable"\n',
            encoding="utf-8")
        (acct / "rbc_2026.csv").write_text(_RH + _RBC_ROWS + _RBC_CIL, encoding="utf-8")
        r = _tjs("-C", root, "run", "--no-input")
        pend = (root / "work" / "pending_elections.json").read_text()
        import json
        eid = json.loads(pend)["accounts"]["margin"]["pending"][0]["event_id"]
        r = _tjs("-C", root, "elections", "margin", "--set", f"{eid}=rollover_s_86_1",
                 "--hint", "allocated_acb_cad=210")
        self.assertEqual(r.returncode, 0, _out(r))
        return root, acct

    def _run(self, root, acct, *lines, strict=True):
        (acct / "frac.tt").write_text("".join(f"{ln}\n" for ln in lines), encoding="utf-8")
        return _tjs("-C", root, "run", "--no-input", *(["--strict"] if strict else []))

    def _corp(self, root):
        return "".join(p.read_text() for p in (root / "work").glob("*_corp.json.diag"))

    def test_any_line_with_the_key_books_it(self):
        with tempfile.TemporaryDirectory() as td:
            root, acct = self._project(td)
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertNotEqual(r.returncode, 0)
            key = _key_of(acct / "rbc_2026.csv", 4)
            self.assertEqual([k for k in _keys(_out(r)) if k], [key])
            [line] = _unbooked(_out(r))
            self.assertIn("] 2026-06-18 spin-off ZZP.TO→ZZS.TO (on 2026-06-15) cash in lieu "
                          "12.00 CAD of a fractional share: NOT booked", line)
            self.assertIn("the SELL line ending with this row= key", line)
            note = f"note: booked by hand (row={key} at inputs/margin/frac.tt:"
            # The key on the BUY line, the sale in the window without it.
            r = self._run(root, acct, f"{_FRAC_BUY} row={key}", _FRAC_SELL)
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertIn(note + "1): spin-off ZZP.TO→ZZS.TO on 2026-06-15: the 12.00 CAD "
                          "cash in lieu is booked by hand: a sale of 0.5 ZZS.TO on 2026-06-18 "
                          "(inputs/margin/frac.tt:2).", self._corp(root))
            # The key on the second of two sales in the window.
            r = self._run(root, acct, _FRAC_BUY, "BUYSELL 2026-06-18 10:00:01 ZZS.TO -0.25 CAD "
                          "24 6 0", f"BUYSELL 2026-06-18 10:00:02 ZZS.TO -0.25 CAD 24 6 0 "
                          f"row={key}")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertIn(note + "3)", self._corp(root))
            # A sale out of the window, carrying the key.
            r = self._run(root, acct, _FRAC_BUY,
                          f"BUYSELL 2026-10-01 10:00:00 ZZS.TO -0.5 CAD 24 12 0 row={key}")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertIn(note + "2): spin-off", self._corp(root))
            self.assertNotIn("UNBOOKED", _out(r))

    def test_an_edited_row_prints_its_new_key(self):
        with tempfile.TemporaryDirectory() as td:
            root, acct = self._project(td)
            old = _key_of(acct / "rbc_2026.csv", 4)
            r = self._run(root, acct, _FRAC_BUY, f"{_FRAC_SELL} row={old}")
            self.assertEqual(r.returncode, 0, _out(r))
            (acct / "rbc_2026.csv").write_text(
                _RH + _RBC_ROWS + _RBC_CIL.replace('"12.00"', '"13.00"'), encoding="utf-8")
            new = _key_of(acct / "rbc_2026.csv", 4)
            self.assertNotEqual(new, old)
            r = self._run(root, acct, _FRAC_BUY, f"{_FRAC_SELL} row={old}", strict=False)
            self.assertEqual(r.returncode, 1, _out(r))
            self.assertIn(f"inputs/margin/frac.tt:2: row={old} names no UNBOOKED row of "
                          f"this run", r.stderr)
            # The line the refusal asks for: the row's key now.
            self.assertIn(new, _keys(_out(r)))
            [line] = [ln for ln in _unbooked(_out(r)) if new in ln]
            self.assertIn(f"inputs/margin/frac.tt:2 names row={old}, not this row's key", line)
            r = self._run(root, acct, _FRAC_BUY, f"{_FRAC_SELL} row={new}")
            self.assertEqual(r.returncode, 0, _out(r))


class TestQuestradeChainCopyStaysBooked(unittest.TestCase):
    """The review of TJ-5663 (P2-2): a chain booked by its key stays booked
    when an overlapping export holding the same rows, one that sorts
    first, is added: those rows are a copy (TJ-5652's rule for a parse's
    row in two exports)."""

    def test_an_overlapping_export_added_later(self):
        from _support.qt_disposals import QT_BUY, qt_dis
        chain = (qt_dis("SPNA", 10) + qt_dis("SPNW", 5, "SPNW WT")
                 + qt_dis("SPNX", -20, "SPNX WT"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
                'local_timezone = "America/Toronto"\nsource_currencies = []\n\n'
                '[accounts.margin]\ntype = "taxable"\n', encoding="utf-8")
            acct = root / "inputs" / "margin"
            acct.mkdir(parents=True)
            (acct / "qt.csv").write_text(QH + QT_BUY + _DEP + chain, encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input")
            [key] = [k for k in _keys(_out(r)) if k]
            self.assertEqual(row_key_parts(key)[:2], ("qt.csv", 4))
            (acct / "manual.tt").write_text(
                f"BUYSELL 2025-08-25 12:00:00 SPNA.TO 10 CAD 0 0 0 row={key}\n",
                encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, _out(r))
            # The same three rows in another download, sorting first.
            (acct / "a_qt.csv").write_text(QH + chain, encoding="utf-8")
            r = _tjs("-C", root, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, _out(r))
            self.assertNotIn("UNBOOKED", _out(r))
            corp = "".join(p.read_text() for p in (root / "work").glob("*_corp.json.diag"))
            self.assertEqual(corp.count(f"note: booked by hand (row={key} at "
                                        f"inputs/margin/manual.tt:1): "), 1, corp)
            # Unbooked, the chain is said once, at the first copy.
            (acct / "manual.tt").unlink()
            r = _tjs("-C", root, "run", "--no-input")
            [first] = [k for k in _keys(_out(r)) if k]
            self.assertEqual(row_key_parts(first), ("a_qt.csv", 2, row_key_parts(key)[2]))


class TestCoinbaseSendsByKey(unittest.TestCase):
    """A Coinbase send that arrived short on Kraken (its network fee has
    no fair value offline) and a decided Coinbase payment with none:
    each UNBOOKED line names the Coinbase row the send was read from, a
    .tt line carrying it books it, and `tjs crypto-sends` says so."""

    CB = ("ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,"
          "Price at Transaction,Subtotal,Total (inclusive of fees and/or spread),"
          "Fees and/or Spread,Notes\n"
          "c2,2025-06-01 12:00:00 UTC,Buy,BTC,0.002,CAD,140000,280,280,0,Bought 0.002 BTC\n"
          "c6,2025-08-01 12:00:00 UTC,Send,BTC,0.001,CAD,,,,0,Sent BTC to an address\n"
          "c7,2025-08-09 12:00:00 UTC,Send,BTC,0.0005,CAD,,,,0,Sent BTC to an address\n")
    KR = ("txid,refid,time,type,subtype,aclass,asset,wallet,amount,fee,balance\n"
          "LD1DDD,RD1,2025-08-01 12:05:00,deposit,,currency,XXBT,spot,0.00099,0,0.00099\n")

    def test_the_fee_and_the_payment_booked_by_key(self):
        import json
        from _support.crypto_sends import _cli, _home_rates, _rates_file
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            acct = root / "inputs" / "crypto"
            acct.mkdir(parents=True)
            (root / "taxjson.toml").write_text(
                '[settings]\nlocal_timezone = "America/Toronto"\nyear = 2025\n'
                'country = "canada"\nbase_currency = "CAD"\nsource_currencies = ["USD"]\n'
                '[accounts.crypto]\ntype = "taxable"\ncrypto = true\n')
            (acct / "cb_2025.csv").write_text(self.CB)
            (acct / "kr_ledgers.csv").write_text(self.KR)
            (root / "work").mkdir()
            _rates_file(root / "work" / "to_base.csv")
            home = Path(td) / "home"
            home.mkdir()
            _home_rates(home)
            fee_key = _key_of(acct / "cb_2025.csv", 3)
            pay_key = _key_of(acct / "cb_2025.csv", 4)
            r = _cli(root, home, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            # The network fee hidden in the short send: the send's row.
            [line] = [ln for ln in _unbooked(r.stdout + r.stderr) if "network fee" in ln]
            self.assertTrue(line.startswith(f"warning: UNBOOKED: [row={fee_key}] 2025-08-01 "
                                            f"08:00:00 0.00001 BTC sent (the network fee "), line)
            doc = json.loads(_cli(root, home, "crypto-sends", "crypto", "--json").stdout)
            [pay] = [x["id"] for x in doc["accounts"]["crypto"]["sends"]]
            (acct / "sends.json").write_text(json.dumps({"sends": {pay: {"decision": "payment"}}}))
            s = _cli(root, home, "run", "--no-input", "--strict")
            self.assertNotEqual(s.returncode, 0)
            self.assertEqual(sorted(k for k in _keys(s.stdout + s.stderr) if k),
                             sorted([fee_key, pay_key]))
            view = _cli(root, home, "crypto-sends", "crypto")
            self.assertIn("NOT BOOKED — no fair value for", view.stdout + view.stderr)
            (acct / "manual.tt").write_text(
                f"BUYSELL 2025-08-01 08:00:00 BTC -0.00001 CAD 150000 1.50 0 row={fee_key}\n"
                f"BUYSELL 2025-08-09 08:00:00 BTC -0.0005 CAD 150000 75 0 row={pay_key}\n")
            r = _cli(root, home, "run", "--no-input", "--strict")
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])
            self.assertNotIn("UNBOOKED", r.stdout + r.stderr)
            diag = (root / "work" / "crypto_crypto_sends.diag").read_text()
            for k, n in ((fee_key, 1), (pay_key, 2)):
                self.assertIn(f"note: booked by hand (row={k} at inputs/crypto/manual.tt:{n})",
                              diag)
            view = _cli(root, home, "crypto-sends", "crypto")
            out = view.stdout + view.stderr
            self.assertNotIn("NOT BOOKED", out)
            for sid, k in ((pay, pay_key), ("cb-20250801T080000-BTC-0.001-fee", fee_key)):
                self.assertIn(f"booked by hand — {sid} (row={k} at inputs/crypto/manual.tt:",
                              " ".join(out.split()))


if __name__ == "__main__":
    unittest.main()
