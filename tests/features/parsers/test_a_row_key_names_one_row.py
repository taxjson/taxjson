"""A `row=` booking names one row (backlog TJ-6004, TJ-5671's hash).

A row key's hash was 8 hex digits, and a booking cleared every UNBOOKED
line of the account's parse with its hash, in whatever file, as a copy of
the row it named. Two different rows whose hashes agree in those digits
(two Webull dividends in two exports) were both cleared by one `.tt` line:
the second dividend was in no book, `tjs run --strict` exited 0 and `tjs
sum` showed the first dividend alone, with no word. The hash is now 16 hex
digits (lib/brokerages/base ROW_KEY_HASH_LEN): the second row stays
UNBOOKED and stops `--strict`. A key of 8, as builds before the change
printed it, is refused (lib/tt_format `row_key_of`), naming the form and
the two ways out.

The same cells in another export are a copy of the row only where the
parse's dedup reads the two exports as copies of one broker account's
statement (bin/taxjson_sort `export_pairs`: one broker account, rows
overlapping on the dates both cover). Then one line books both and the
console says so (lib/booked_rows `booked_copies`). The same cells in two
broker accounts' exports, or on two statements of different years (an
undated row), are two rows: each stays UNBOOKED until its own line books
it, and a second line can book it (the refusal of two lines is keyed on
the file and the hash). Two exports whose names show alike once masked are
two files to a key (base `unique_shown_names`: the second `#2`).

All data synthetic: made-up account ids, the made-up tickers ZZQ and
SAMPLQ, made-up amounts.
"""
import re
import tempfile
import unittest
from pathlib import Path

from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project
from taxjson.lib import booked_rows as BR
from taxjson.lib.brokerages.base import (LEGACY_ROW_KEY_HASH_LEN, ROW_KEY_HASH_LEN,
                                         ROW_TOKEN_PATTERN, legacy_row_key,
                                         row_key_parts, row_token,
                                         row_token_text, unique_shown_names)
from taxjson.lib import tt_format as TT
from taxjson.lib.cash_lines import CashLineError, parse_line as cash_line

_HEAD = ("Webull Securities (Canada) Ltd.\nSynthetic Demo Statement\n"
         "Account Number: {acct}\nDate Range: January 1 2025 - {end}\n\n"
         '"Currency","Date","Action Code","Symbol","Security Description","Type Code",'
         '"Quantity","Price","Proceeds"\n')
# The backlog's repro: two dividends of two exports whose rows' hashes
# agree in their first 8 hex digits (8bab72c2).
_A = _HEAD.format(acct="99900099", end="March 31 2025") + (
    'USD,15-01-2025,BUY,@ZZQ,ZZQ CORP,EQ,100,9.00,"(900.00)"\n'
    "USD,03-03-2025,DIV,@ZZQ,ZZQ CORP,EQ,,,241.87\n")
_B = _HEAD.format(acct="99900099", end="June 30 2025") + (
    'USD,01-04-2025,BUY,@ZZQ,ZZQ CORP,EQ,10,10.00,"(100.00)"\n'
    "USD,02-06-2025,DIV,@ZZQ,ZZQ CORP,EQ,,,870.47\n")
_DIV_A = "DIVIDEND 2025-03-03 10:00:00 ZZQ.US 100 USD 0 241.87"
_DIV_B = "DIVIDEND 2025-06-02 10:00:00 ZZQ.US 110 USD 0 870.47"


def _project(td, files):
    root = accounts_files_project(td, files={f"margin/{n}": t for n, t in files.items()})
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text().replace("source_currencies = []",
                                             'source_currencies = ["USD"]'))
    return root


def _keys(text):
    """The keys the UNBOOKED lines of `text` name, by file."""
    keys = (row_token_text(m) for m in
            re.finditer(r"UNBOOKED: \[" + ROW_TOKEN_PATTERN + r"\]", text))
    return {row_key_parts(k)[0]: k for k in keys}


def _dividend(root):
    code, out, err = inproc(root, "sum")
    assert code == 0, out + err
    lines = out.splitlines()
    head = next(ln.split() for ln in lines if ln.split()[:1] == ["ACCOUNT"])
    row = next(ln.split() for ln in lines if ln.split()[:1] == ["margin"])
    return row[head.index("DIVIDEND")]


class TestTwoRowsOfOneShortHash(unittest.TestCase):
    """The backlog's repro through `tjs run`, `--strict` and `tjs sum`."""

    def _run(self, td, tt_lines, *flags):
        root = _project(td, {"a.csv": _A, "b.csv": _B})
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out + err)
        keys = _keys(out + err)
        (root / "inputs" / "margin" / "hand.tt").write_text(
            "".join(f"{ln(keys)}\n" for ln in tt_lines))
        code, out, err = inproc(root, "run", "--no-input", *flags)
        return root, keys, code, out + err

    def test_the_two_keys_differ_past_the_old_width(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys, code, _out = self._run(td, [])
        a, b = row_key_parts(keys["a.csv"])[2], row_key_parts(keys["b.csv"])[2]
        self.assertEqual(len(a), ROW_KEY_HASH_LEN)
        self.assertEqual(a[:LEGACY_ROW_KEY_HASH_LEN], b[:LEGACY_ROW_KEY_HASH_LEN])
        self.assertNotEqual(a, b)

    def test_one_booking_clears_its_row_alone(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys, code, out = self._run(td, [lambda k: f"{_DIV_A} row={k['a.csv']}"])
            self.assertEqual(code, 0, out)
            self.assertIn(f"UNBOOKED: [row={keys['b.csv']}] 02-06-2025 DIV ZZQ (amount 870.47)",
                          out)
            diag = (root / "work" / "margin_webull.json.diag").read_text()
            self.assertIn(f"note: booked by hand (row={keys['a.csv']} at "
                          f"inputs/margin/hand.tt:1): 03-03-2025 DIV ZZQ", diag)
            self.assertIn(f"warning: UNBOOKED: [row={keys['b.csv']}]", diag)
            self.assertNotIn("the same row as", diag)
            # The first dividend alone is booked, and the second is said.
            self.assertEqual(_dividend(root), "326.52")
            code, out, err = inproc(root, "run", "--no-input", "--strict")
        self.assertEqual(code, 1, out + err)
        self.assertIn("--strict: margin: webull input has event(s) the parser could not book",
                      err)
        self.assertIn(keys["b.csv"], out + err)

    def test_each_row_booked_by_its_own_key(self):
        # Booking both stopped the run ("book the same UNBOOKED row ...
        # keep one of the lines"), and keeping one gave the silent case.
        with tempfile.TemporaryDirectory() as td:
            root, keys, code, out = self._run(
                td, [lambda k: f"{_DIV_A} row={k['a.csv']}",
                     lambda k: f"{_DIV_B} row={k['b.csv']}"], "--strict")
            self.assertEqual(code, 0, out)
            self.assertNotIn("UNBOOKED", out)
            diag = (root / "work" / "margin_webull.json.diag").read_text()
        for n, name in ((1, "a.csv"), (2, "b.csv")):
            self.assertIn(f"note: booked by hand (row={keys[name]} at inputs/margin/hand.tt:{n})",
                          diag)

    def test_an_older_key_is_refused_and_the_new_one_shown(self):
        def old(k):
            key = k["a.csv"]
            return f"{_DIV_A} row={key[:key.rindex(':') + 1 + LEGACY_ROW_KEY_HASH_LEN]}"
        with tempfile.TemporaryDirectory() as td:
            root, keys, code, out = self._run(td, [old])
        self.assertEqual(code, 1, out)
        self.assertIn("hand.tt:1: row='a.csv:8:", out)
        self.assertIn("is an 8-digit row key from a build before 16-digit keys, a hash two rows "
                      "can share — put on the line the key its row's UNBOOKED line prints now",
                      out)
        self.assertIn("or remove row= where no UNBOOKED line names the row (the parser books "
                      "it now)", out)
        self.assertIn(f"UNBOOKED: [row={keys['a.csv']}]", out)


# Two buys and a dividend: two exports holding them overlap as copies (the
# dedup's two shared rows, bin/taxjson_sort `_overlap_is_copy`).
_ROWS = ('USD,15-01-2025,BUY,@ZZQ,ZZQ CORP,EQ,100,9.00,"(900.00)"\n'
         'USD,16-01-2025,BUY,@ZZQ,ZZQ CORP,EQ,10,9.50,"(95.00)"\n'
         "USD,03-03-2025,DIV,@ZZQ,ZZQ CORP,EQ,,,241.87\n")
_DIV_LINE = 9


def _two_exports(td, names, accts, rows=_ROWS):
    """A project whose margin account holds two Webull exports `names` of
    the broker accounts `accts`, each with `rows`, and the keys the run's
    UNBOOKED lines print, by file."""
    root = _project(td, {n: _HEAD.format(acct=a, end=e) + rows for n, a, e in
                         zip(names, accts, ("March 31 2025", "April 30 2025"))})
    code, out, err = inproc(root, "run", "--no-input")
    assert code == 0, out + err
    return root, _keys(out + err)


def _book(root, *lines):
    (root / "inputs" / "margin" / "hand.tt").write_text("".join(f"{ln}\n" for ln in lines))
    return inproc(root, "run", "--no-input", "--strict")


class TestACopyIsSaid(unittest.TestCase):
    """The same dividend row in two overlapping exports of one broker
    account is one row: the one line books both, and the console says so."""

    def test_the_line_and_its_copy(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, ("a.csv", "b.csv"), ("99900099", "99900099"))
            self.assertEqual(row_key_parts(keys["a.csv"])[2], row_key_parts(keys["b.csv"])[2])
            code, out, err = _book(root, f"{_DIV_A} row={keys['a.csv']}")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(_dividend(root), "326.52")
        self.assertIn(f"note: inputs/margin/hand.tt:1 books row={keys['a.csv']} and its copy "
                      f"row={keys['b.csv']}, the same cells in an overlapping export of the "
                      f"same broker account: one row, booked once", out + err)

    def test_one_row_in_common_is_no_copy(self):
        # One buy in common: too little overlap for the dedup to call the
        # exports copies, so the other export's dividend stays UNBOOKED.
        rows = _ROWS.split("\n", 1)[0] + "\n" + _ROWS.rsplit("\n", 2)[1] + "\n"
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, ("a.csv", "b.csv"), ("99900099", "99900099"),
                                      rows=rows)
            code, out, err = _book(root, f"{_DIV_A} row={keys['a.csv']}")
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"UNBOOKED: [row={keys['b.csv']}]", out + err)
        self.assertNotIn("its copy", out + err)


def _thin(start_b, a_rows, b_rows):
    """Two Webull statements of one broker account, a.csv January to March
    and b.csv from `start_b` to June, each holding the dividend row."""
    head = ("Webull Securities (Canada) Ltd.\nSynthetic Demo Statement\n"
            "Account Number: 99900099\nDate Range: {} - {}\n\n"
            '"Currency","Date","Action Code","Symbol","Security Description","Type Code",'
            '"Quantity","Price","Proceeds"\n')
    div = "USD,03-03-2025,DIV,@ZZQ,ZZQ CORP,EQ,,,241.87\n"
    return {"a.csv": head.format("January 1 2025", "March 31 2025") + a_rows + div,
            "b.csv": head.format(start_b, "June 30 2025") + b_rows + div}


_BUY_JAN = 'USD,15-01-2025,BUY,@ZZQ,ZZQ CORP,EQ,100,9.00,"(900.00)"\n'
_BUY_APR = 'USD,01-04-2025,BUY,@ZZQ,ZZQ CORP,EQ,10,10.00,"(100.00)"\n'


class TestAThinOverlapIsSaid(unittest.TestCase):
    """Two statements of one broker account that overlap too thinly for the
    dedup to read them as copies (no booked row in common, or one): the
    other export's row with the booked row's cells stays UNBOOKED, a line
    under it naming the booked row and both ways out; two lines that book
    the pair are an ATTENTION line on every run (TJ-6004)."""

    def _run(self, td, files):
        root = _project(td, files)
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out + err)
        return root, _keys(out + err)

    def _one_line(self, files, why):
        with tempfile.TemporaryDirectory() as td:
            root, keys = self._run(td, files)
            code, out, err = _book(root, f"{_DIV_A} row={keys['a.csv']}")
            self.assertEqual(code, 1, out + err)        # --strict
            code, out, err = inproc(root, "run", "--no-input")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(_dividend(root), "326.52")
            diag = (root / "work" / "margin_webull.json.diag").read_text()
        said = (f"the same cells as row={keys['a.csv']}, booked at inputs/margin/hand.tt:1; "
                f"a.csv and b.csv are not read as copies ({why}). The same row downloaded "
                f"twice: remove the older export or its overlap, and do not book it again. "
                f"Another event: book it with its own line.")
        flat = " ".join((out + err).split())
        self.assertIn(f"UNBOOKED: [row={keys['b.csv']}]", flat)
        self.assertIn(said, flat)
        lines = diag.splitlines()
        at = next(i for i, ln in enumerate(lines) if f"[row={keys['b.csv']}]" in ln)
        self.assertEqual(lines[at + 1], "  " + said)
        self.assertNotIn("booked twice", flat)

    def _two_lines(self, files, why):
        with tempfile.TemporaryDirectory() as td:
            root, keys = self._run(td, files)
            outs = [_book(root, f"{_DIV_A} row={keys['a.csv']}",
                          f"{_DIV_A} row={keys['b.csv']}") for _ in range(2)]
            self.assertEqual(_dividend(root), "653.05")
        said = (f"inputs/margin/hand.tt:1 and inputs/margin/hand.tt:2 book row={keys['a.csv']} "
                f"and row={keys['b.csv']}, the same cells in two exports of one broker account "
                f"not read as copies ({why}): booked twice. If it is one row downloaded "
                f"twice, remove one of the lines and the older export or its overlap; if two "
                f"events, keep both.")
        for code, out, err in outs:     # every run
            self.assertEqual(code, 0, out + err)
            self.assertIn(said, " ".join((out + err).split()))
            self.assertNotIn("the same cells as", out + err)

    def test_no_booked_row_in_common(self):
        self._one_line(_thin("March 1 2025", _BUY_JAN, _BUY_APR), "no booked row in common")

    def test_no_booked_row_in_common_booked_twice(self):
        self._two_lines(_thin("March 1 2025", _BUY_JAN, _BUY_APR), "no booked row in common")

    def test_one_booked_row_in_common(self):
        self._one_line(_thin("January 1 2025", _BUY_JAN, _BUY_JAN),
                       "one booked row in common, too few to read them as copies")

    def test_one_booked_row_in_common_booked_twice(self):
        self._two_lines(_thin("January 1 2025", _BUY_JAN, _BUY_JAN),
                        "one booked row in common, too few to read them as copies")


class TestTwoBrokerAccounts(unittest.TestCase):
    """The same cells in two broker accounts' exports are two rows (the
    dedup books both): booking one leaves the other UNBOOKED, and a line of
    its own books it."""

    def test_the_other_accounts_row_stays_unbooked(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, ("a.csv", "b.csv"), ("99900099", "99999900"))
            code, out, err = _book(root, f"{_DIV_A} row={keys['a.csv']}")
            self.assertEqual(code, 1, out + err)
            self.assertIn(f"UNBOOKED: [row={keys['b.csv']}]", out + err)
            self.assertIn("--strict: margin: webull input has event(s) the parser could not "
                          "book", err)
            self.assertNotIn("its copy", out + err)
            diag = (root / "work" / "margin_webull.json.diag").read_text()
            self.assertNotIn("the same row as", diag)
            self.assertNotIn("the same cells as", diag)

    def test_each_accounts_row_booked_by_its_own_line(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, ("a.csv", "b.csv"), ("99900099", "99999900"))
            code, out, err = _book(root, f"{_DIV_A} row={keys['a.csv']}",
                                   f"{_DIV_A} row={keys['b.csv']}")
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("UNBOOKED", out + err)
            self.assertNotIn("ATTENTION", out + err)
            self.assertEqual(_dividend(root), "653.05")


class TestOneShownName(unittest.TestCase):
    """Two exports whose names show alike once masked (webull_99***.csv)
    are two files to a key: the second is `#2`, as the parse names its rows'
    source."""

    NAMES = ("webull_99900099.csv", "webull_99999900.csv")

    def test_the_names_a_parse_gives(self):
        self.assertEqual(list(unique_shown_names(self.NAMES).values()),
                         ["webull_99***.csv", "webull_99***.csv#2"])
        self.assertEqual(row_token("webull_99***.csv#2:8:8bab72c25003a9f5"),
                         'row="webull_99***.csv#2:8:8bab72c25003a9f5"')

    def test_two_accounts_under_one_shown_name(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, self.NAMES, ("99900099", "99999900"))
            self.assertEqual(sorted(keys), ["webull_99***.csv", "webull_99***.csv#2"])
            code, out, err = _book(root, f"{_DIV_A} {row_token(keys['webull_99***.csv'])}")
            self.assertEqual(code, 1, out + err)
            self.assertIn(f"UNBOOKED: [{row_token(keys['webull_99***.csv#2'])}]", out + err)
            code, out, err = _book(
                root, f"{_DIV_A} {row_token(keys['webull_99***.csv'])}",
                f"{_DIV_A} {row_token(keys['webull_99***.csv#2'])}")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(_dividend(root), "653.05")

    def test_a_copy_under_one_shown_name_is_said(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, self.NAMES, ("99900099", "99900099"))
            first, copy = keys["webull_99***.csv"], keys["webull_99***.csv#2"]
            code, out, err = _book(root, f"{_DIV_A} {row_token(first)}")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(_dividend(root), "326.52")
        self.assertIn(f"note: inputs/margin/hand.tt:1 books {row_token(first)} and its copy "
                      f"{row_token(copy)}, the same cells in an overlapping export", out + err)

    def test_the_numbers_order_is_said(self):
        # A key whose `#N` names no export (one was removed or renamed):
        # the refusal says what orders the numbers.
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, self.NAMES, ("99900099", "99999900"))
            gone = keys["webull_99***.csv#2"].replace("#2:", "#3:")
            (root / "inputs" / "margin" / "hand.tt").write_text(f"{_DIV_A} {row_token(gone)}\n")
            code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, out + err)
        flat = " ".join(err.split())
        self.assertIn(f"inputs/margin/hand.tt:1: {row_token(gone)} names no UNBOOKED row", flat)
        self.assertIn("Exports whose names show alike (an account number masked) are `<name>`, "
                      "`<name>#2`, ... in the order of their file names: adding, removing or "
                      "renaming one renumbers those after it.", flat)

    def test_two_lines_for_a_row_and_its_copy_are_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = _two_exports(td, self.NAMES, ("99900099", "99900099"))
            code, out, err = _book(
                root, f"{_DIV_A} {row_token(keys['webull_99***.csv'])}",
                f"{_DIV_A} {row_token(keys['webull_99***.csv#2'])}")
        self.assertEqual(code, 1, out + err)
        self.assertIn("inputs/margin/hand.tt:1 and inputs/margin/hand.tt:2 book the same "
                      "UNBOOKED row", err)


def _ib(year):
    return (
        "Statement,Header,Field Name,Field Value\n"
        "Statement,Data,BrokerName,Interactive Brokers\n"
        "Statement,Data,Title,Activity Statement\n"
        f'Statement,Data,Period,"January 1, {year} - December 31, {year}"\n'
        "Account Information,Header,Field Name,Field Value\n"
        "Account Information,Data,Account,U1234567\n"
        "Trades,Header,DataDiscriminator,Asset Category,Currency,Account,Symbol,Date/Time,"
        "Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code\n"
        f'Trades,Data,Order,Stocks,USD,U1234567,SAMPLQ,"{year}-03-02, 10:00:00",10,10,0,-100,'
        "-1,0,0,0,O\n"
        "Fees,Header,Subtitle,Currency,Date,Description,Amount\n"
        "Fees,Data,Other Fees,USD,,Snapshot Quote Fee,-10.00\n")


class TestAnUndatedRowOnTwoStatements(unittest.TestCase):
    """One broker account's statements of two years, each with an undated
    fee row of the same cells: two fees, the statements not overlapping, so
    each is booked by its own line."""

    def _project(self, td):
        root = _project(td, {"ib_2024.csv": _ib(2024), "ib_2025.csv": _ib(2025)})
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out + err)
        keys = _keys(out + err)
        self.assertEqual(row_key_parts(keys["ib_2024.csv"])[2],
                         row_key_parts(keys["ib_2025.csv"])[2])
        return root, keys

    def test_one_line_books_its_own_statements_fee(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = self._project(td)
            code, out, err = _book(
                root, f"FEE 2024-12-31 10:00:00 USD 10.00 row={keys['ib_2024.csv']}")
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"UNBOOKED: [row={keys['ib_2025.csv']}]", out + err)
        self.assertNotIn("its copy", out + err)
        # The line under it names the booked row and why they are two.
        self.assertIn(f"the same cells as row={keys['ib_2024.csv']}, booked at "
                      f"inputs/margin/hand.tt:1; ib_2024.csv and ib_2025.csv are not read as "
                      f"copies (their periods do not meet: ib_2024.csv 2024-01-01 to "
                      f"2024-12-31, ib_2025.csv 2025-01-01 to 2025-12-31)",
                      " ".join((out + err).split()))

    def test_each_fee_booked_by_its_own_line(self):
        with tempfile.TemporaryDirectory() as td:
            root, keys = self._project(td)
            code, out, err = _book(
                root, f"FEE 2024-12-31 10:00:00 USD 10.00 row={keys['ib_2024.csv']}",
                f"FEE 2025-12-31 10:00:00 USD 10.00 row={keys['ib_2025.csv']}")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("UNBOOKED", out + err)
        # Two statements whose periods do not meet: nothing to ask.
        self.assertNotIn("booked twice", out + err)


class TestTheKeyForms(unittest.TestCase):
    """The key's two widths, read without a run."""

    NEW_A = "a.csv:8:8bab72c25003a9f5"
    NEW_B = "b.csv:8:8bab72c2371586c0"

    def test_an_older_key_is_named_as_one(self):
        self.assertTrue(legacy_row_key("a.csv:8:8bab72c2"))
        self.assertTrue(legacy_row_key("my (1).csv:8:8bab72c2"))
        for other in (self.NEW_A, "a.csv:8:8bab72c", "a.csv:0:8bab72c2", "a.csv:8:8BAB72C2",
                      "", None):
            self.assertFalse(legacy_row_key(other), other)
        self.assertIsNone(row_key_parts("a.csv:8:8bab72c2"))
        with self.assertRaisesRegex(ValueError, r"^m\.tt:1: row='a\.csv:8:8bab72c2' is an "
                                                r"8-digit row key from a build before 16-digit keys"):
            TT.row_key_of("INTEREST 2025-05-01 10:00:00 CAD 1.00 row=a.csv:8:8bab72c2",
                          "m.tt:1")

    def test_a_cashmove_line_names_an_older_key_for_what_it_is(self):
        with self.assertRaisesRegex(CashLineError, r"row='a\.csv:8:8bab72c2' is an UNBOOKED "
                                                   r"row's key"):
            cash_line("CASHMOVE 2025-03-03 CAD 125.00 spot row=a.csv:8:8bab72c2", "m.tt:1")

    def test_two_keys_alike_in_8_digits_are_two_rows(self):
        with tempfile.TemporaryDirectory() as td:
            tt = Path(td) / "hand.tt"
            tt.write_text(f"{_DIV_A} row={self.NEW_A}\n{_DIV_B} row={self.NEW_B}\n")
            got = BR.read_bookings([tt], "margin")
        self.assertEqual([b.key for b in got], [self.NEW_A, self.NEW_B])

    def test_a_booking_clears_its_hash_alone(self):
        own = BR.Booking(self.NEW_A, *row_key_parts(self.NEW_A), "inputs/margin/hand.tt:1")
        diag = (f"warning: UNBOOKED: [row={self.NEW_A}] 03-03-2025 DIV ZZQ: a\n"
                f"warning: UNBOOKED: [row={self.NEW_B}] 02-06-2025 DIV ZZQ: b\n")
        new = BR.booked_text(diag, [own])
        self.assertEqual(new.splitlines()[1:], [diag.splitlines()[1]])
        self.assertEqual(BR.booked_copies(new), [])

    def test_another_exports_row_is_a_copy_only_where_the_dedup_says(self):
        own = BR.Booking(self.NEW_A, *row_key_parts(self.NEW_A), "inputs/margin/hand.tt:1")
        other = "b.csv:9:" + row_key_parts(self.NEW_A)[2]
        diag = (f"warning: UNBOOKED: [row={self.NEW_A}] 03-03-2025 DIV ZZQ: a\n"
                f"warning: UNBOOKED: [row={other}] 03-03-2025 DIV ZZQ: a\n")
        for copies, left in ((None, 1), (lambda a, b: ("", ""), 1),
                             (lambda a, b: (BR.PAIR_COPY, ""), 0)):
            new = BR.booked_text(diag, [own], copies)
            self.assertEqual(new.count("UNBOOKED"), left, copies)
            self.assertEqual(len(BR.booked_copies(new)), 1 - left)
        # Two lines that book the row and its copy: refused.
        two = BR.Booking(other, *row_key_parts(other), "inputs/margin/hand.tt:2")
        self.assertEqual(BR.booked_text(diag, [own, two], lambda a, b: ("", "")).count("UNBOOKED"),
                         0)
        with self.assertRaisesRegex(BR.BookedRowError, "hand.tt:1 and inputs/margin/hand.tt:2 "
                                                       "book the same UNBOOKED row"):
            BR.booked_text(diag, [own, two], lambda a, b: (BR.PAIR_COPY, ""))

    def test_two_lines_of_one_row_refused_by_file_and_hash(self):
        other = "b.csv:8:" + row_key_parts(self.NEW_A)[2]
        with tempfile.TemporaryDirectory() as td:
            tt = Path(td) / "hand.tt"
            tt.write_text(f"{_DIV_A} row={self.NEW_A}\n{_DIV_A} row={other}\n")
            self.assertEqual(len(BR.read_bookings([tt], "margin")), 2)
            tt.write_text(f"{_DIV_A} row={self.NEW_A}\n{_DIV_A} row=a.csv:9:"
                          f"{row_key_parts(self.NEW_A)[2]}\n")
            with self.assertRaisesRegex(BR.BookedRowError, "book the same UNBOOKED row"):
                BR.read_bookings([tt], "margin")


if __name__ == "__main__":
    unittest.main()
