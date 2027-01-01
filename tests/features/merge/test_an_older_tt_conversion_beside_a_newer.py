"""An old converted .tt file kept beside a new one of the same book is named
(backlog TJ-5214).

taxjson-convert-tt writes a row's second date on its line now (`traded=`,
a trade's on the settle basis; `settled=`, an income row's that settled
later), and both dates are part of the row's id. A file written before
that and one written now, of the same book, in one account folder: the
trades (and the income rows that settle later) have different ids, so the
run books them twice, and the duplicate-rows ATTENTION that names the rows
two .tt files share named only the rows whose ids still agreed. Two .tt
files are separate records, both booked (docs/settings.md "Duplicate rows
across files"); now a line of one file that is a row of the other as the
older writer wrote it (its id with the line's one date as both dates) is
named too, and the older file when every row of it is in the newer: its
other lines (a RENAME, a cash line) named to copy over first; otherwise it
says to delete the doubled rows' lines alone. With no other line to copy the
file only repeats the newer: refused, not booked (TJ-6282;
test_a_tt_file_that_only_repeats_another.py).
All data synthetic.
"""
import tempfile
import unittest
from pathlib import Path

from taxjson.bin.taxjson_sort import plan_dedup, repeated_tt_files, tt_files_of
from taxjson.lib.tt_format import tt_to_json
from _style import CapturedWidth

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# One book: a buy traded Mar 3 that settled Mar 5, a sale traded Jun 2
# that settled Jun 4, a dividend paid Mar 28, and interest paid Dec 31
# that settled Jan 2.
NEW = ("BUYSELL 2025-03-05 09:30:00 ZZQ.TO 100 CAD 10.00 1000.00 0.00 traded=2025-03-03\n"
       "BUYSELL 2025-06-04 09:30:00 ZZQ.TO -40 CAD 12.00 480.00 0.00 traded=2025-06-02\n"
       "DIVIDEND 2025-03-28 16:00:00 ZZQ.TO 100 CAD 0.50 50.00\n"
       "INTEREST 2025-12-31 16:00:00 CAD 3.21 settled=2026-01-02\n")
# The same book as the older writer wrote it: one date a line, the trades'
# settlement dates (the settle basis), the income rows' pay dates.
OLD = ("BUYSELL 2025-03-05 09:30:00 ZZQ.TO 100 CAD 10.00 1000.00 0.00\n"
       "BUYSELL 2025-06-04 09:30:00 ZZQ.TO -40 CAD 12.00 480.00 0.00\n"
       "DIVIDEND 2025-03-28 16:00:00 ZZQ.TO 100 CAD 0.50 50.00\n"
       "INTEREST 2025-12-31 16:00:00 CAD 3.21\n")


def _rows(**files):
    return _converted(files)[0]


def _converted(files, plan_of=plan_dedup):
    """The rows of each .tt file, and `plan_of` over them with the files'
    lines (`tt_files_of`, read while the files are there)."""
    out, metas = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in sorted(files.items()):
            p = Path(tmp) / name
            p.write_text(text, encoding="utf-8")
            doc = tt_to_json(p, "margin", True)
            out += [dict(t, source=name) for t in doc["transactions"]]
            metas.append(doc["metadata"])
        plan = plan_of(out, tt_files=tt_files_of(metas))
    return out, plan


def _plan(**files):
    return _converted(files)[1]


def _refused(**files):
    """What a run refuses of these files."""
    return _converted(files, repeated_tt_files)[1]


RENAME = "RENAME 2025-07-02 ZZQ.TO ZZR.TO\n"
CASHMOVE = "CASHMOVE 2025-03-03 USD +500.00 own\n"


class TestTheOlderFileIsNamed(unittest.TestCase):

    def test_every_doubled_row_is_named_and_the_older_file(self):
        plan = _plan(**{"book_new.tt": NEW, "book_old.tt": OLD})
        self.assertEqual(len(plan.keep), 8)          # (a sort of rows alone books both)
        said = [a for a in plan.attention if "taxjson-convert-tt" in a]
        self.assertEqual(len(said), 1, plan.attention)
        for part in ("dedup: 3 line(s) of book_old.tt (2025-03-05 BUYSELL ZZQ.TO 100; "
                     "2025-06-04 BUYSELL ZZQ.TO -40; 2025-12-31 INTEREST CASH 0) are rows of "
                     "book_new.tt as taxjson-convert-tt wrote them before a row's second date "
                     "was written on its line (`settled=` / `traded=`)",
                     "both copies are booked: each of those rows twice"):
            self.assertIn(part, said[0])
        # The dividend, alike in both, keeps its own line.
        same = [a for a in plan.attention if "identical line(s)" in a]
        self.assertEqual(len(same), 1)
        self.assertIn("2025-03-28 DIVIDEND ZZQ.TO 100", same[0])

    def test_a_trade_basis_conversion_is_named_too(self):
        # The older writer on the trade basis wrote the trade date.
        old = OLD.replace("2025-03-05 09:30:00 ZZQ.TO 100", "2025-03-03 09:30:00 ZZQ.TO 100")
        said = [a for a in _plan(**{"a.tt": NEW, "b.tt": old}).attention
                if "taxjson-convert-tt" in a]
        self.assertEqual(len(said), 1)
        self.assertIn("3 line(s) of b.tt", said[0])

    def test_part_of_a_file_is_named_without_calling_it_older(self):
        plan = _plan(**{"a.tt": NEW, "b.tt": OLD.splitlines(True)[0]
                        + "BUYSELL 2025-08-01 09:30:00 ZZQ.TO 5 CAD 11.00 55.00 0.00\n"})
        said = [a for a in plan.attention if "taxjson-convert-tt" in a]
        self.assertEqual(len(said), 1)
        self.assertIn("1 line(s) of b.tt (2025-03-05 BUYSELL ZZQ.TO 100)", said[0])
        self.assertIn("If each is one trade written in both files, delete those lines from "
                      "b.tt (b.tt:1); keep every other line of it.", said[0])
        self.assertNotIn("delete b.tt", said[0])

    def test_two_fills_alike_are_each_named(self):
        # Two identical lines (one order filled twice): the second is marked
        # `[fill #2]` in either file, and each is named.
        fill = NEW.splitlines(True)[0]
        old_fill = OLD.splitlines(True)[0]
        plan = _plan(**{"a.tt": fill * 2, "b.tt": old_fill * 2})
        self.assertEqual(len(plan.keep), 4)
        said = [a for a in plan.attention if "taxjson-convert-tt" in a]
        self.assertEqual(len(said), 1)
        self.assertIn("2 line(s) of b.tt", said[0])
        (why,) = _refused(**{"a.tt": fill * 2, "b.tt": old_fill * 2})
        self.assertIn("/b.tt only repeats inputs/margin/a.tt", why)


class TestTheOlderFilesOtherLines(unittest.TestCase):
    """A line of the older file that books no row (a RENAME, a cash line):
    deleting the file would lose it, so it is named to copy first."""

    def test_a_rename_or_a_cash_line_is_named_to_copy_first(self):
        for extra in (RENAME, CASHMOVE):
            with self.subTest(extra.split()[0]):
                plan = _plan(**{"book_new.tt": NEW, "book_old.tt": OLD + extra})
                (said,) = [a for a in plan.attention if "taxjson-convert-tt" in a]
                self.assertEqual(_refused(**{"book_new.tt": NEW, "book_old.tt": OLD + extra}), [])
                self.assertIn(f"Every row of book_old.tt is a row of book_new.tt, and 1 other "
                              f"line(s) of book_old.tt are not in book_new.tt (book_old.tt:5 "
                              f"`{extra.strip()}`): if each row is one trade written in both files, "
                              f"copy those lines to book_new.tt, then delete "
                              f"book_old.tt, the older conversion.", said)

    def test_a_line_written_twice_there_and_once_here(self):
        # Two moves in kind alike: the newer file has one of them.
        move = "INKIND 2025-06-10 ZZQ.TO -5 CAD 9.00 plan=tfsa\n"
        plan = _plan(**{"book_new.tt": NEW + move, "book_old.tt": OLD + move * 2})
        (said,) = [a for a in plan.attention if "taxjson-convert-tt" in a]
        self.assertIn(f"1 other line(s) of book_old.tt are not in book_new.tt (book_old.tt:6 `{move.strip()}`)", said)

    def test_every_line_to_copy_is_named(self):
        # Five: the first three with their words, the rest by line number.
        extra = RENAME + CASHMOVE + ("CASHBAL 2025-06-30 USD 400\n"
                                     "CASHOPEN 2025-01-01 USD 0 0\nCASHBAL 2025-12-31 USD 500\n")
        plan = _plan(**{"book_new.tt": NEW, "book_old.tt": OLD + extra})
        (said,) = [a for a in plan.attention if "taxjson-convert-tt" in a]
        self.assertIn("5 other line(s) of book_old.tt are not in book_new.tt (book_old.tt:5 "
                      f"`{RENAME.strip()}`; book_old.tt:6 `{CASHMOVE.strip()}`; book_old.tt:7 "
                      "`CASHBAL 2025-06-30 USD 400`; and book_old.tt:8-9): if each row", said)

    def test_a_line_the_newer_file_holds_too_needs_no_copy(self):
        (said,) = _refused(**{"book_new.tt": NEW + RENAME, "book_old.tt": OLD + "  " + RENAME})
        self.assertIn("book_old.tt only repeats inputs/margin/book_new.tt: delete "
                      "inputs/margin/book_old.tt, then tjs run. All its 5 lines are there too", said)

    def test_comments_and_blank_lines_are_no_lines_to_copy(self):
        (said,) = _refused(**{"book_new.tt": NEW, "book_old.tt": "# converted\n\n" + OLD})
        self.assertIn("book_old.tt only repeats inputs/margin/book_new.tt", said)

    def test_two_copies_of_the_older_file_are_each_named(self):
        said = sorted(_refused(**{"book_new.tt": NEW, "book_old.tt": OLD, "book_old2.tt": OLD}))
        self.assertEqual(len(said), 2, said)
        for name, line in zip(("book_old.tt", "book_old2.tt"), said):
            self.assertIn(f"inputs/margin/{name} only repeats inputs/margin/book_new.tt: delete "
                          f"inputs/margin/{name}", line)
            self.assertIn("as taxjson-convert-tt wrote them before a row's second date", line)

    def test_without_the_files_lines_the_rows_lines_alone(self):
        # (the files' lines not given: a stand-alone sort of rows alone)
        said = [a for a in plan_dedup(_rows(**{"a.tt": NEW, "b.tt": OLD})).attention
                if "taxjson-convert-tt" in a]
        self.assertIn("If each is one trade written in both files, delete those lines "
                      "from b.tt; keep every other line of it.", said[0])
        self.assertNotIn("delete b.tt", said[0])


class TestWhatIsNotNamed(unittest.TestCase):

    def test_two_new_files_say_identical_lines_only(self):
        plan = plan_dedup(_rows(**{"a.tt": NEW, "b.tt": NEW}))
        self.assertFalse([a for a in plan.attention if "taxjson-convert-tt" in a])

    def test_one_file_is_not_compared_with_itself(self):
        plan = plan_dedup(_rows(**{"a.tt": NEW + OLD}))
        self.assertFalse([a for a in plan.attention if "taxjson-convert-tt" in a])

    def test_an_export_is_not_a_tt_file(self):
        rows = _rows(**{"a.tt": NEW, "b.tt": OLD})
        for t in rows:
            if t["source"] == "b.tt":
                t["source"] = "b.csv"
        self.assertFalse([a for a in plan_dedup(rows).attention if "taxjson-convert-tt" in a])

    def test_another_trade_on_the_settlement_day(self):
        old = OLD.replace("ZZQ.TO 100 CAD 10.00 1000.00", "ZZQ.TO 100 CAD 10.10 1010.00")
        rows = _rows(**{"a.tt": NEW, "b.tt": old.splitlines(True)[0]})
        self.assertFalse([a for a in plan_dedup(rows).attention if "taxjson-convert-tt" in a])


class TestTheRunSaysIt(unittest.TestCase):
    """`tjs run` on an account folder holding both files: it stops and names
    the older one; with a line of its own, the ATTENTION on its console."""

    def test_the_run_stops_and_names_the_older_file(self):
        import os
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        with tempfile.TemporaryDirectory() as tmp:
            root = accounts_files_project(Path(tmp), files={"margin/book_new.tt": NEW,
                                                            "margin/book_old.tt": OLD})
            code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, out[-1000:] + err[-1000:])
        self.assertIn("inputs/margin/book_old.tt only repeats inputs/margin/book_new.tt: delete "
                      "inputs/margin/book_old.tt, then tjs run", " ".join((out + err).split()))

    def test_the_console_names_a_rename_line_to_copy(self):
        import os
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        with tempfile.TemporaryDirectory() as tmp:
            root = accounts_files_project(Path(tmp), files={"margin/book_new.tt": NEW,
                                                            "margin/book_old.tt": OLD + RENAME})
            code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        text = " ".join((out + err).split())
        self.assertIn("copy those lines to book_new.tt, then delete book_old.tt", text)
        self.assertNotIn("only repeats", text)


if __name__ == "__main__":
    unittest.main()
