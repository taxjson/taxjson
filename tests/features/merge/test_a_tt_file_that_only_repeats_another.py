"""A .tt file every line of which is in another .tt file of its account is
refused, the file to delete named (backlog TJ-6282; the owner's ruling).

Two hand-kept .tt files are separate records and both are booked, so a copy
left in the folder (a backup under another name, an older conversion) booked
every trade and income row twice: a gain of 50.00 filed as 100.00 with an
ATTENTION only. A file with a line of its own is no copy: its shared lines
keep that ATTENTION. Two true trades alike in every figure are stated by
writing the line twice in one file. All data synthetic."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from taxjson.bin.taxjson_sort import RepeatedTtFile, deduplicate, repeated_tt_files, tt_files_of
from taxjson.lib.crypto_sends import GENERATED_MARK
from taxjson.lib.tt_format import tt_to_json
from taxjson.model.transaction import TaxTransaction
from _style import CapturedWidth

_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


BUY = "BUYSELL 2025-01-06 09:30:00 ZXQ.TO 10 CAD 10.00 100.00 0.00\n"
SELL = "BUYSELL 2025-03-03 09:30:00 ZXQ.TO -10 CAD 15.00 150.00 0.00\n"
DIV = "DIVIDEND 2025-02-28 16:00:00 ZXQ.TO 10 CAD 0.50 5.00\n"
RENAME = "RENAME 2025-07-02 ZYQ.TO ZYR.TO\n"
CASH = "CASHMOVE 2025-03-03 USD +50.00 own\n"
BOOK = BUY + SELL + DIV


def _said(accounts=None, **files):
    """The refusals for .tt files {name without .tt: text}; `accounts`:
    {name: its account}, margin's where none is given."""
    rows, metas = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in sorted(files.items()):
            acct = (accounts or {}).get(name, "margin")
            p = Path(tmp) / acct / f"{name}.tt"
            p.parent.mkdir(exist_ok=True)
            p.write_text(text, encoding="utf-8")
            doc = tt_to_json(p, acct, True)
            rows += doc["transactions"]
            metas.append(doc["metadata"])
        return repeated_tt_files(rows, tt_files_of(metas))


class TestWhichFileIsNamed(unittest.TestCase):

    def _named(self, **files):
        out = []
        for ln in _said(**files):
            self.assertIn(" only repeats ", ln)
            a, b = ln.split(": delete ")[0].split("dedup: ")[1].split(" only repeats ")
            out.append((a.split("/")[-1], b.split("/")[-1]))
        return out

    def test_a_copy(self):
        (ln,) = _said(trades=BOOK, hand=BOOK, )
        # Of two files alike the longer name is the copy's.
        self.assertIn("dedup: inputs/margin/trades.tt only repeats inputs/margin/hand.tt: delete "
                      "inputs/margin/trades.tt, then tjs run. All its 3 lines are there too", ln)
        self.assertIn("either can go", ln)
        self.assertIn("(a line twice in one .tt file is two trades)", ln)
        self.assertEqual(self._named(**{"trades": BOOK, "trades (1)": BOOK}),
                         [("trades (1).tt", "trades.tt")])
        self.assertEqual(self._named(**{"copy": BOOK, "trades": BOOK}), [("copy.tt", "trades.tt")])
        self.assertEqual(self._named(a=BOOK, b=BOOK, c=BOOK), [("b.tt", "a.tt"), ("c.tt", "a.tt")])

    def test_the_file_with_less_in_it(self):
        # whatever the names, and through a chain
        self.assertEqual(self._named(a=BUY + SELL, trades=BOOK), [("a.tt", "trades.tt")])
        self.assertNotIn("either can go", _said(a=BUY + SELL, trades=BOOK)[0])
        self.assertEqual(self._named(a=BUY, b=BUY + SELL, c=BOOK), [("a.tt", "c.tt"), ("b.tt", "c.tt")])

    def test_one_line(self):
        (ln,) = _said(hand=BUY, trades=BOOK)
        self.assertIn("Its one line is there too (2025-01-06 BUYSELL ZXQ.TO 10)", ln)
        self.assertIn("If they are other trades or payments that are alike in every figure, write "
                      "it into inputs/margin/trades.tt too", ln)

    def test_the_same_lines_otherwise_written(self):
        spaced = "# mine\n\n" + BOOK.replace(" CAD ", "   CAD ").replace("10.00 100.00", "10 100")
        self.assertEqual(self._named(a=BOOK, bb=spaced), [("bb.tt", "a.tt")])
        self.assertEqual(self._named(a=BUY * 2, bb=BUY), [("bb.tt", "a.tt")])
        self.assertEqual(self._named(a=BOOK + RENAME, bb=BOOK + RENAME), [("bb.tt", "a.tt")])
        self.assertEqual(self._named(a=CASH, bb=CASH), [("bb.tt", "a.tt")])


    def test_the_file_whose_lines_say_more_is_kept(self):
        # A row's id leaves these out: deleting the file that has them moved a
        # trust's December income into the next year, and booked a warrant's
        # exercise as a loss.
        roc = "ADJUST 2025-01-15 00:00:00 ZXQ.TO CAD -3.00 type=roc"
        warrant = "ASSIGN 2025-06-02 09:30:00 ZXQ.WT.TO -100 CAD 0 0 0"
        for line, more in ((DIV[:-1], " record=2024-12-31 label=distribution"),
                           (DIV[:-1], " ex=2024-12-30"), (DIV[:-1], " dealer=CA"),
                           (roc, " record=2024-12-31"), (warrant, " exercise_of=ZXQ.TO"),
                           (SELL[:-1], " cash_leg=none"),
                           (BUY[:-1], " row=q.csv:8:2af44b49bdb12f7a")):
            with self.subTest(line + more):
                plain, full = BUY * 2 + line + "\n", BUY * 2 + line + more + "\n"
                for names in (("a", "a_long"), ("a_long", "a")):
                    said = _said(**dict(zip(names, (plain, full))))
                    self.assertEqual(len(said), 1)
                    self.assertIn(f"margin/{names[0]}.tt only repeats inputs/margin/{names[1]}.tt", said[0])
                    self.assertNotIn("either can go", said[0])
                # alike in it too: a copy, as ever
                self.assertIn("either can go", _said(a=full, b=full)[0])

    def test_cash_lines_are_counted(self):
        # Two conversions alike are the line twice: the file of one is the copy.
        fx = "FXCONV 2025-03-05 USD 400.00 CAD 542.00 at=webull\n"
        for line in (fx, CASH):
            with self.subTest(line):
                self.assertEqual(self._named(fx=line, fx_2025=line * 2), [("fx.tt", "fx_2025.tt")])

    def test_two_moves_in_kind_alike_are_counted(self):
        # Each INKIND line answers one transfer row of the export.
        move = "INKIND 2025-06-10 ZXQ.TO -5 CAD 9.00 plan=tfsa\n"
        (ln,) = _said(b=BUY + move, b_all=BUY + move * 2)
        self.assertIn("delete inputs/margin/b.tt, then tjs run", ln)
        self.assertNotIn("either can go", ln)
        self.assertEqual(_said(b=BUY + SELL + move, b_all=BUY + move * 2), [])
        # (a line two files state once all the same: the fuller file is kept)
        self.assertEqual(self._named(a=BUY + RENAME, bb=BUY + RENAME * 2), [("a.tt", "bb.tt")])

    def test_two_names_masked_alike(self):
        (ln,) = _said(**{"99900088": BUY, "99900099": BUY})
        self.assertIn("delete inputs/margin/99***.tt (the file of 1 line(s), number 2 by name), then", ln)
        (ln,) = _said(**{"99900088": BUY, "99900099": BUY + SELL})
        self.assertIn("delete inputs/margin/99***.tt (the file of 1 line(s)), then", ln)


class TestWhatIsNoCopy(unittest.TestCase):

    def test_each_file_says_something_the_other_does_not(self):
        rec, label = DIV[:-1] + " record=2024-12-31\n", DIV[:-1] + " label=distribution\n"
        self.assertEqual(_said(a=BUY + rec, b=BUY + label), [])
        self.assertEqual(_said(a=BUY + rec, b=BUY + DIV[:-1] + " record=2025-02-14\n"), [])

    def test_two_old_lines_and_one_row_of_two_dates(self):
        # 2025-01-06 and 2025-01-07 are each a date of the one row: one of
        # the two trades is in no other file. The older writer's line has the
        # day the newer's has; one of the row's other day may be a purchase
        # of that day, and is asked about, never refused.
        new = BUY[:-1] + " settled=2025-01-07\n"
        nxt = BUY.replace("01-06", "01-07")
        self.assertEqual(_said(hand=BUY + nxt, conv=new + SELL), [])
        self.assertEqual(len(_said(hand=BUY, conv=new + SELL)), 1)
        self.assertEqual(_said(hand=nxt, conv=new + SELL), [])
        settled = nxt[:-1] + " traded=2025-01-06\n"
        self.assertEqual(len(_said(hand=nxt, conv=settled + SELL)), 1)
        self.assertEqual(_said(hand=BUY, conv=settled + SELL), [])
        self.assertEqual(_said(hand=BUY + new, conv=new + SELL), [])
        two = new + nxt[:-1] + " settled=2025-01-08\n"
        self.assertEqual(len(_said(hand=BUY + nxt, conv=two + SELL)), 1)
        self.assertEqual(_said(hand=nxt + nxt.replace("01-07", "01-08"), conv=two + SELL), [])

    def test_a_line_of_its_own(self):
        other = BUY.replace("2025-01-06", "2025-01-07")
        for text in (BUY + other, BUY * 2 + SELL, BUY + RENAME, BUY + CASH):
            with self.subTest(text):
                self.assertEqual(_said(a=BOOK, b=text), [])

    def test_lines_that_two_files_state_once_all_the_same(self):
        split = "SPLIT 2025-07-02 09:30:00 ZXQ.TO ZXQ.TO 2\n"
        for text in ("", "# notes\n", RENAME, split, "CASHBAL 2025-06-30 USD 400\n"):
            with self.subTest(text):
                self.assertEqual(_said(a=BOOK + text, b=text), [])
                self.assertEqual(_said(a=text, b=text), [])

    def test_the_line_twice_in_one_file(self):
        self.assertEqual(_said(a=BUY * 2), [])

    def test_files_of_two_accounts(self):
        self.assertEqual(_said({"b": "cash"}, a=BOOK, b=BOOK), [])

    def test_the_file_taxjson_writes_is_not_the_one_to_delete(self):
        # The run writes crypto_sends.tt again from the sends classified:
        # deleting it, or a line added to it, would not last.
        sends = f"{GENERATED_MARK}\n{SELL}"
        [said] = _said(crypto_sends=sends, mine=SELL)
        self.assertIn("inputs/margin/mine.tt only repeats inputs/margin/crypto_sends.tt: delete "
                      "inputs/margin/mine.tt, then tjs run.", said)
        self.assertTrue(said.endswith(
            "taxjson writes inputs/margin/crypto_sends.tt from the sends you classified: to keep "
            "your own line instead, record the send as `self` (tjs crypto-sends margin)."), said)
        self.assertNotIn("either can go", said)
        # All of it in a larger file of the person's: nothing to delete.
        self.assertEqual(_said(crypto_sends=sends, mine=BOOK), [])
        # A person's own file of that name is one like another.
        [said] = _said(crypto_sends=SELL, mine=SELL)
        self.assertIn("delete inputs/margin/crypto_sends.tt", said)

    def test_a_file_that_cannot_be_read_now(self):
        doc = {"metadata": {}, "transactions": []}
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.tt"
            p.write_text(BOOK, encoding="utf-8")
            doc = tt_to_json(p, "margin", True)
        rows = [dict(t, source=n) for n in ("a.tt", "b.tt") for t in doc["transactions"]]
        self.assertEqual(repeated_tt_files(rows, tt_files_of([doc["metadata"]])), [])
        self.assertEqual(repeated_tt_files(rows, {}), [])


class TestTheRun(unittest.TestCase):

    def _run(self, files):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = accounts_files_project(Path(tmp.name), files=files)

        def tjs(*a):
            code, out, err = inproc(root, *a)
            return code, out, err
        return root, tjs

    def test_refused_then_deleted(self):
        root, tjs = self._run({"margin/trades.tt": BOOK, "margin/trades_old.tt": BUY + SELL})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 1, out[-1000:] + err[-1000:])
        text = " ".join((out + err).split())
        self.assertIn("inputs/margin/trades_old.tt only repeats inputs/margin/trades.tt: delete "
                      "inputs/margin/trades_old.tt, then tjs run", text)
        self.assertTrue((root / "inputs/margin/trades_old.tt").is_file())
        # `tjs check-tt` says it before a run, in its words: the project,
        # the account, either file (it looks beside the one named).
        for item in ((), ("margin",), ("inputs/margin/trades_old.tt",), ("inputs/margin/trades.tt",)):
            with self.subTest(item=item):
                code, out, _err = tjs("check-tt", *item, "--json")
                (p,) = json.loads(out)["problems"]
                self.assertEqual((code, p["severity"], p["file"].rsplit("/", 1)[-1]),
                                 (1, "error", "trades_old.tt"))
                self.assertIn(p["message"], text)
        (root / "inputs/margin/trades_old.tt").unlink()
        self.assertEqual(tjs("check-tt")[0], 0)
        self.assertEqual(tjs("run", "--no-input")[0], 0)
        self.assertEqual(json.loads(tjs("sum", "--json")[1])["totals"]["realized"], 50.0)

    def test_two_true_trades_alike(self):
        # The way out the refusal names: 20 bought at 10, 20 sold at 15.
        _root, tjs = self._run({"margin/trades.tt": BOOK + BUY + SELL})
        self.assertEqual(tjs("run", "--no-input")[0], 0)
        self.assertEqual(json.loads(tjs("sum", "--json")[1])["totals"]["realized"], 100.0)

    def test_a_shared_line_goes_on(self):
        _root, tjs = self._run({"margin/a.tt": BUY + SELL,
                                "margin/b.tt": DIV + BUY + SELL.replace("2025-03-03", "2025-03-04")})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        self.assertIn("identical line(s)", " ".join((out + err).split()))

    def test_the_attention_names_what_one_line_alone_says(self):
        _root, tjs = self._run({"margin/a.tt": BUY + DIV[:-1] + " record=2025-02-14\n",
                                "margin/b.tt": BUY + DIV[:-1] + " label=distribution\n"})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        text = " ".join((out + err).split())
        self.assertIn("1 of them say more in one file than in the other (2025-02-28 DIVIDEND ZXQ.TO 10: "
                      "`record=2025-02-14` in a.tt, `label=distribution` in b.tt): keep the line that says "
                      "it, or write it on the line you keep.", text)

    def test_a_purchase_the_day_after(self):
        # 01-07 is the settle day of the other file's purchase of 01-06: 20
        # bought at 10.00, 10 sold at 15.00. Booked, and asked about.
        _root, tjs = self._run({"margin/hand.tt": BUY.replace("01-06", "01-07"),
                                "margin/conv.tt": BUY[:-1] + " settled=2025-01-07\n", "margin/s.tt": SELL})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        self.assertIn("If each is one trade written in both files, delete those lines from hand.tt (hand.tt:1)",
                      " ".join((out + err).split()))
        doc = json.loads(tjs("sum", "--json")[1])
        self.assertEqual((doc["totals"]["realized"], doc["readiness"]["complete"]), (50.0, True))

    def test_two_moves_in_kind_deleted_as_told(self):
        # Two contributions of 5 alike; the file with one of them is the copy.
        head = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,Gross Amount,"
                "Commission,Net Amount,Currency,Account #,Activity Type,Account Type\n")
        out_ = "".join(f"2025-06-10,2025-06-10,TF6,ZXQ.TO,ZXQ CORP TRANSFER OUT {x},-5,0,0,0,0,CAD,99900099,"
                       "Transfers,Individual\n" for x in "AB")
        move = "INKIND 2025-06-10 ZXQ.TO -5 CAD 15.00 plan=tfsa\n"
        root, tjs = self._run({"margin/q.csv": head + out_, "margin/b.tt": BUY + move,
                               "margin/b_all.tt": BUY + move * 2})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 1)
        self.assertIn("delete inputs/margin/b.tt, then tjs run", " ".join((out + err).split()))
        (root / "inputs/margin/b.tt").unlink()
        self.assertEqual(tjs("run", "--no-input")[0], 0)
        self.assertEqual(json.loads(tjs("sum", "--json")[1])["totals"]["realized"], 50.0)

    def test_the_attention_of_two_old_lines_for_one_row(self):
        _root, tjs = self._run({"margin/hand.tt": BUY + BUY.replace("01-06", "01-07"),
                                "margin/conv.tt": BUY[:-1] + " settled=2025-01-07\n" + SELL})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        self.assertIn("conv.tt has 1 such row(s) for the 2 lines: delete from hand.tt (hand.tt:1-2) only a "
                      "line whose trade is in conv.tt.",
                      " ".join((out + err).split()))

    def test_deleted_as_told_the_figure_is_the_fuller_files(self):
        # A December record date: income of 2024, in either file's order.
        full = BUY + DIV.replace("02-28", "01-15")[:-1] + " record=2024-12-31 label=distribution\n"
        plain = BUY + DIV.replace("02-28", "01-15")
        root, tjs = self._run({"margin/trades.tt": plain, "margin/trades_dated.tt": full})
        code, out, err = tjs("run", "--no-input")
        self.assertEqual(code, 1)
        self.assertIn("delete inputs/margin/trades.tt, then tjs run", " ".join((out + err).split()))
        (root / "inputs/margin/trades.tt").unlink()
        self.assertEqual(tjs("run", "--no-input")[0], 0)
        self.assertEqual(json.loads(tjs("sum", "--json")[1])["totals"]["dividend"], 0.0)

    def test_the_stage_refuses_the_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            metas, rows = [], []
            for n in ("a.tt", "b.tt"):
                (Path(tmp) / n).write_text(BUY, encoding="utf-8")
                doc = tt_to_json(Path(tmp) / n, "margin", True)
                metas.append(doc["metadata"])
                rows += [TaxTransaction(**{**t, "source": n}) for t in doc["transactions"]]
            with self.assertRaises(RepeatedTtFile), redirect_stderr(io.StringIO()):
                deduplicate(rows, tt_files=tt_files_of(metas))


if __name__ == "__main__":
    unittest.main()
