"""A book in work/ that the last run's list (work/.deps/run.json) does not
name as its account's is no clean book, whether taxjson.toml names the
account or not: every filing command refuses it, naming the file and what to
do, the views and run-clean say it, the run's warnings say the same, and the
run's check of the filed years does not check a year while one is there
(TJ-6185). With no list, a list that is a link, or one that contradicts the
loss checks beside it, none is listed; an entry the sweep would take for no
output lists nothing; an account the last run skipped for no input has no
book listed, whatever list is put back. Every reader finds the books by one
discovery: no name with no account, no .tt file's conversion. The run never
moves or removes such a book, and no reader of the run's books (the radar,
the options reports, the closing summary, the solver's check) reads a wash
file no record shows taxjson wrote: move it out of work/, the refusal and the
run say, never to run again. A full run's own check of an account outlives
one a partial run saved. A list there that no reader takes is no first run's:
the run keeps an older taxjson's files beside the records. Before, an
account whose input folder was emptied kept an older taxjson's books (no list
named them for the sweep), a book put back by hand, a removed account's gains
file or a book a damaged list named, and `tjs sum` and `tjs form-export`
served them with `books_state` clean and Schedule 3 complete. Synthetic data
only: made-up tickers, amounts under 1,000."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project
from taxjson.lib.checklist import NO_ACTIVITY_INPUT_DO, UNLISTED_BOOKS_DO

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# A crypto gain of 150.00 (margin), an equity gain of 5.00 (second).
COIN_150 = ("BUYSELL 2025-01-07 10:00:00 ZZC 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZC -10 CAD 25 250 0\n")
GAIN_5 = ("BUYSELL 2025-01-06 10:00:00 ZZB.TO 1 CAD 10 -10 0\n"
          "BUYSELL 2025-03-06 10:00:00 ZZB.TO -1 CAD 15 15 0\n")
MARGIN = '[accounts.margin]\ntype = "taxable"\n'
SECOND = '[accounts.second]\ntype = "taxable"\n'
BOOKS = "work/margin_base.json, work/margin_gains.json"
SAID = (f"books in work/ that the last `tjs run` neither built nor listed: {BOOKS} (an "
        f"older taxjson's, or put back by hand) — put the account's export back in "
        f"inputs/margin, or move the books out of work/, then `tjs run`")
WARNED = (f"Its books in work/ from earlier runs STILL EXIST: {BOOKS}. No run lists them, "
          f"so this one neither removes them nor vouches for them: the views still count "
          f"them and the filing commands refuse them until you put the account's export "
          f"back in inputs/margin, or move the books out of work/, then `tjs run`.")
# With no list at all, every book in work/.
NO_LIST = ("books in work/ that no `tjs run` has listed: {books} (its list of the books it "
           "built, work/.deps/run.json, is missing or damaged) — {do}")
ALL_BOOKS = (f"{BOOKS}, work/second_base.json, work/second_gains.json, "
             f"work/second_gains_wash.json")
FILING = ("sum", "estimate", "carryover", "form-export")
# What a refusal says of a wash file no stage of the project writes.
MOVE_WASH = ("move work/margin_gains_wash.json out of work/ (no stage of this project "
             "writes it), then `tjs run`")
ONLY_COPY = '{"transactions": [], "note": "only copy"}'
# A full run lists them (an entry the sweep takes for none, the export there).
A_FULL_RUN = "a full `tjs run` (no --account) builds and lists them"
# What the filing commands say of a taxable account with no input and no books:
# its own problem, which a run does not cure either (TJ-6002).
NO_INPUT = "tjs sum: error: no activity export or .tt for taxable account(s) margin"


class _Project(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project("p")

    def project(self, name: str) -> None:
        """A new project at `name`: margin a crypto account; second's table
        added later (`add_second`)."""
        self.root = accounts_files_project(
            self.tmp / name, accounts={"margin": "taxable", "second": "taxable"},
            files={"margin/trades.tt": COIN_150},
            settings='local_timezone = "America/Toronto"\nprovince = "ON"')
        self.edit_toml(lambda t: t.replace(MARGIN, MARGIN + "crypto = true\n")
                       .replace(SECOND, ""))

    def run_ok(self):
        code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def edit_toml(self, edit):
        toml = self.root / "taxjson.toml"
        toml.write_text(edit(toml.read_text()))

    def add_second(self):
        """[accounts.second] with a gain of 5.00."""
        self.edit_toml(lambda t: t + SECOND)
        (self.root / "inputs" / "second" / "t.tt").write_text(GAIN_5)

    def aside(self, rel: str) -> Path:
        """`rel` of the project moved out of it."""
        to = self.tmp / "aside" / self.root.name / rel.replace("/", "_")
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.root / rel), str(to))
        return to

    def figures(self):
        """(`tjs sum --json`'s realized, Schedule 3's gain), both clean."""
        code, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        exp = json.loads(out)
        self.assertTrue(exp["books_state"]["clean"], exp["books_state"])
        self.assertTrue(exp["readiness"]["complete"], exp["readiness"])
        return doc["totals"]["realized"], exp["totals"]["gain_all"]

    def refused_everywhere(self, said):
        """Every filing command refuses with `said` alone (no `tjs run` fix
        of its own: it does not cure it), close-year locks nothing, --force
        neither; the views and run-clean say it, the books where they were."""
        books = {n: (self.root / "work" / n).read_bytes() for n in self.books()}
        for cmd in FILING:
            with self.subTest(cmd):
                code, out, err = inproc(self.root, cmd, "--json")
                self.assertEqual((code, out), (1, ""), err[-1000:])
                self.assertEqual(err, f"tjs {cmd}: error: {said}\n")
        for force in ((), ("--force",)):
            with self.subTest("close-year", force=force):
                code, _out, err = inproc_let_go(self.root, "close-year", "--yes", *force)
                self.assertEqual(code, 1, err[-1000:])
                self.assertIn(said, err)
        self.assertFalse((self.root / "filed").exists()
                         and any((self.root / "filed").iterdir()))
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertEqual(json.loads(out)["books_state"]["problems"],
                         [{"kind": "unlisted-books", "text": said}])
        code, out, err = inproc(self.root, "checklist", "--run", "--only", "run-clean", "--json")
        doc = json.loads(out)
        step, = [s for s in doc["steps"] if s["id"] == "run-clean"]
        self.assertEqual(step["status"], "attention", step)
        self.assertEqual(step["problems"], [{"kind": "unlisted-books", "text": said}])
        # Its next step is the problem's own: a run alone does not cure it.
        self.assertEqual(doc["next"]["do"], UNLISTED_BOOKS_DO, doc["next"])
        self.assertEqual({n: (self.root / "work" / n).read_bytes() for n in self.books()},
                         books)

    def sum_refused(self) -> str:
        code, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        return err

    def books(self):
        return sorted(p.name for p in (self.root / "work").glob("margin_*.json"))

    def run_list(self, edit):
        """work/.deps/run.json's instances edited in place."""
        run = self.root / "work" / ".deps" / "run.json"
        doc = json.loads(run.read_text())
        edit(doc["instances"])
        run.write_text(json.dumps(doc))

    def refused_by(self, cmds, said):
        """Each of `cmds` refuses, exit 1, saying `said`."""
        for cmd in cmds:
            with self.subTest(cmd):
                code, out, err = inproc(self.root, *cmd, "--json")
                self.assertEqual((code, out), (1, ""), err[-1000:])
                self.assertIn(said, err)


class TestAnOlderTaxjsonsBooksOfAnAccountWithNoInput(_Project):
    """TJ-6185's repro: no list (an older taxjson's work/), the account's
    export taken out, another account added."""

    def setUp(self):
        super().setUp()
        self.run_ok()
        self.aside("work/.deps")
        self.aside("inputs/margin/trades.tt")
        self.add_second()

    def test_refused_and_said(self):
        err = self.run_ok()
        self.assertIn(WARNED, err)
        self.assertTrue((self.root / "work" / "margin_gains.json").is_file())
        self.refused_everywhere(SAID)

    def test_moved_out_of_work(self):
        self.run_ok()
        for n in ("margin_base.json", "margin_gains.json"):
            self.aside(f"work/{n}")
        self.assertNotIn("STILL EXIST", self.run_ok())
        # A taxable account with no input and no books: its own refusal.
        self.assertTrue(self.sum_refused().startswith(NO_INPUT))
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", ""))
        self.run_ok()
        self.assertEqual(self.figures(), (5.0, 5.0))

    def test_its_export_put_back(self):
        self.run_ok()
        shutil.copy2(self.tmp / "aside" / "p" / "inputs_margin_trades.tt",
                     self.root / "inputs" / "margin" / "trades.tt")
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))


class TestABookPutBackByHand(_Project):
    """The books of an account whose input was taken out, which the next run
    removed, copied back by hand: every shape of TJ-6076 (a crypto account's
    gains file alone, its base book alone, both; an equity account's gains
    and wash files with new file times or their first ones) is refused,
    naming the files copied (TJ-6185)."""

    def test_after_a_run_that_removed_it(self):
        for name, books in (("both", ("margin_base.json", "margin_gains.json")),
                            ("gains alone", ("margin_gains.json",)),
                            ("base alone", ("margin_base.json",))):
            with self.subTest(name):
                self.project(name.replace(" ", "_"))
                self.add_second()
                self.run_ok()
                self.assertEqual(self.figures(), (155.0, 155.0))
                kept = {n: (self.root / "work" / n).read_bytes() for n in books}
                self.aside("inputs/margin/trades.tt")
                # The run removes the books it listed, and says it.
                err = self.run_ok()
                self.assertNotIn("STILL EXIST", err)
                self.assertEqual(self.books(), [])
                self.assertTrue(self.sum_refused().startswith(NO_INPUT))
                for n, data in kept.items():
                    (self.root / "work" / n).write_bytes(data)
                self.refused_everywhere(SAID.replace(BOOKS, ", ".join(f"work/{n}" for n in books)))

    def test_an_equity_accounts_gains_and_wash(self):
        books = ("second_gains.json", "second_gains_wash.json")
        said = ("books in work/ that the last `tjs run` neither built nor listed: "
                + ", ".join(f"work/{n}" for n in books))
        for times in ("new", "kept"):
            with self.subTest(times=times):
                self.project(f"equity_{times}")
                self.add_second()
                self.run_ok()
                self.assertEqual(self.figures(), (155.0, 155.0))
                kept = {n: self.aside(f"work/{n}") for n in books}
                for n, at in kept.items():
                    shutil.copy2(at, self.root / "work" / n)
                self.aside("inputs/second/t.tt")
                self.run_ok()
                self.assertFalse(any((self.root / "work" / n).exists() for n in books))
                for n, at in kept.items():
                    if times == "kept":
                        shutil.copy2(at, self.root / "work" / n)
                    else:
                        (self.root / "work" / n).write_bytes(at.read_bytes())
                self.refused_by((("sum",), ("carryover",), ("form-export",)), said)


class TestARunWithAccount(_Project):

    def test_leaves_the_listed_books_to_the_next_full_run(self):
        """A run with --account removes nothing: the books the last run
        listed stay, said, until a full run removes them. They are not books
        no run lists."""
        self.add_second()
        self.run_ok()
        self.aside("inputs/margin/trades.tt")
        code, _out, err = inproc_let_go(self.root, "run", "--no-input", "--account", "margin")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn(f"Its books in work/ from earlier runs STILL EXIST: {BOOKS}. The views "
                      f"still count them until a full `tjs run` (no --account) that builds "
                      f"at least one account's books removes them.", err)
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertNotIn("unlisted-books",
                         [p["kind"] for p in json.loads(out)["books_state"]["problems"]])
        self.assertNotIn("STILL EXIST", self.run_ok())
        self.assertEqual(self.books(), [])


class TestARunThatBuildsNoBooks(_Project):

    def test_says_the_books_stay(self):
        """Every account empty: the run returns before its sweep, the books
        the last run listed stay, and it says so where a run with --account
        said a full run would remove them."""
        self.run_ok()
        self.aside("inputs/margin/trades.tt")
        code, _out, err = inproc_let_go(self.root, "run", "--no-input", "--account", "margin")
        self.assertEqual(code, 0, err[-2000:])
        self.assertIn("that builds at least one account's books removes them.", err)
        err = self.run_ok()
        self.assertIn("no account had any input — nothing was computed", err)
        self.assertIn(f"The books in work/ from earlier runs stay as they were: {BOOKS}. A run "
                      f"that builds no account's books removes none of them.", err)
        for n in ("margin_base.json", "margin_gains.json"):
            self.assertTrue((self.root / "work" / n).is_file(), n)


class TestNoListAtAll(_Project):
    """With no list (removed, or an older taxjson's work/), no book is one a
    run listed, whatever its own record says, until a full run writes it."""

    def setUp(self):
        super().setUp()
        self.add_second()
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def test_the_records_folder_removed(self):
        # An older taxjson's work/: no list, no record. One full run lists
        # every book it builds.
        self.aside("work/.deps")
        code, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn(NO_LIST.format(books=ALL_BOOKS,
                                     do="a full `tjs run` (no --account) builds and lists "
                                        "them"), err)
        self.assertIn("work/to_base.csv is not the file the last `tjs run` wrote", err)
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def test_a_list_nested_too_deeply_to_read(self):
        # JSON nested too deeply is no list, never a traceback: in the
        # filing commands, the views and the run that writes it anew.
        (self.root / "work" / ".deps" / "run.json").write_text(
            '{"format": 2, "instances": ' + "[" * 12500 + "]" * 12500 + "}\n")
        for cmd in (("sum", "--json"), ("form-export", "--form", "schedule3", "--json")):
            with self.subTest(cmd):
                code, out, err = inproc(self.root, *cmd)
                self.assertEqual((code, out), (1, ""), err[-1000:])
                self.assertNotIn("Traceback", err)
                self.assertIn(NO_LIST.format(books=ALL_BOOKS, do="a full `tjs run` (no "
                                             "--account) builds and lists them"), err)
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertEqual([p["kind"] for p in json.loads(out)["books_state"]["problems"]],
                         ["unlisted-books"])
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def test_the_list_moved_out_after_a_run_that_skipped_an_account(self):
        # The records kept, the list moved out twice: margin's crypto gains
        # with no list are the run's books no more than second's.
        self.aside("work/.deps/run.json")
        self.aside("inputs/margin/trades.tt")
        self.assertIn(WARNED, self.run_ok())
        self.refused_everywhere(SAID)
        os.replace(self.root / "work" / ".deps" / "run.json", self.tmp / "aside" / "run2.json")
        self.refused_everywhere(NO_LIST.format(
            books=ALL_BOOKS, do="put the account's export back in inputs/margin, or move the "
                                "books out of work/, then `tjs run`"))
        # A full run lists the books it builds: second's; margin's stay unlisted.
        self.run_ok()
        self.refused_everywhere(SAID)


class TestTheListMovedOutTwice(_Project):
    """The review's repro, margin an equity account: Schedule 3, `tjs list`
    and `tjs close-year --force` were clean at 155.00, the lock 150.00 for
    margin, from the records of a run that no longer built its books."""

    def test_refused(self):
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", MARGIN))
        (self.root / "inputs" / "margin" / "trades.tt").write_text(
            COIN_150.replace(" ZZC ", " ZZC.TO "))
        self.add_second()
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))
        self.aside("work/.deps/run.json")
        self.aside("inputs/margin/trades.tt")
        self.run_ok()
        os.replace(self.root / "work" / ".deps" / "run.json", self.tmp / "aside" / "run2.json")
        said = NO_LIST.format(
            books="work/margin_base.json, work/margin_gains.json, work/margin_gains_wash.json, "
                  "work/second_base.json, work/second_gains.json, work/second_gains_wash.json",
            do="put the account's export back in inputs/margin, or move the books out of "
               "work/, then `tjs run`")
        self.refused_by([("form-export", "--form", "schedule3"), ("sum",)], said)
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(json.loads(out)["books_state"]["problems"],
                         [{"kind": "unlisted-books", "text": said}])
        code, _out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(said, err)
        self.assertFalse((self.root / "filed").exists() and any((self.root / "filed").iterdir()))


class TestADamagedList(_Project):

    def setUp(self):
        super().setUp()
        self.add_second()
        self.run_ok()

    def test_an_entry_that_names_nothing(self):
        # The review's repro: margin's entries made null. Its export is
        # there: a full run lists them.
        self.run_list(lambda inst: inst.update({"work/margin_base.json": None,
                                                "work/margin_gains.json": None}))
        self.refused_everywhere(SAID.replace(
            "put the account's export back in inputs/margin, or move the books out of "
            "work/, then `tjs run`", "a full `tjs run` (no --account) builds and lists them"))
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def test_an_entry_of_another_account(self):
        def other(inst):
            inst["work/margin_gains.json"] = dict(inst["work/margin_gains.json"],
                                                  account="second")
        self.run_list(other)
        self.refused_by([("sum",), ("form-export", "--form", "schedule3")],
                        "books in work/ that the last `tjs run` neither built nor listed: "
                        "work/margin_gains.json (an older taxjson's, or put back by hand)")


class TestAnAccountTakenOut(_Project):
    """Books in work/ of an account taxjson.toml no longer names, put back
    after the run that removed them: every reader would count them."""

    def setUp(self):
        super().setUp()
        self.add_second()
        self.run_ok()
        self.saved = {n: (self.root / "work" / n).read_bytes() for n in self.books()}
        self.times = {n: (self.root / "work" / n).stat().st_mtime for n in self.saved}
        self.aside("inputs/margin/trades.tt")
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", ""))
        self.run_ok()
        self.assertEqual(self.books(), [])
        self.assertEqual(self.figures(), (5.0, 5.0))

    def put_back(self, *names):
        # With their own file times, as `mv` or `cp -p` puts a file back: by the
        # clock, a put-back more than a second after the run (a loaded machine)
        # lists `stale-gains` of the other account too (backlog TJ-6401).
        for n in names:
            path = self.root / "work" / n
            path.write_bytes(self.saved[n])
            os.utime(path, (self.times[n], self.times[n]))

    def test_its_gains_file_alone(self):
        # The review's repro: gains-base filed 155.00, `tjs sum` realized
        # 155.00, Schedule 3 5.00, every one clean.
        self.put_back("margin_gains.json")
        said = ("books in work/ that the last `tjs run` neither built nor listed: "
                "work/margin_gains.json (an older taxjson's, or put back by hand) — name margin "
                "in taxjson.toml again with its export in inputs/margin, or move the books out "
                "of work/, then `tjs run`")
        self.refused_by([("sum",), ("gains-base",), ("form-export", "--form", "schedule3")],
                        said)
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(json.loads(out)["books_state"]["problems"],
                         [{"kind": "unlisted-books", "text": said}])

    def test_its_books(self):
        # Its base book too: one problem, not orphan-books beside it.
        self.put_back("margin_base.json", "margin_gains.json")
        self.refused_by([("sum",), ("gains-base",), ("form-export", "--form", "schedule3")],
                        f"books in work/ that the last `tjs run` neither built nor listed: "
                        f"{BOOKS}")
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual([p["kind"] for p in json.loads(out)["books_state"]["problems"]],
                         ["unlisted-books"])


class TestAWashFileNoRunWrote(_Project):
    """A crypto account alone has no wash pass: a run removed a wash file of
    its name, whoever wrote it; now only one its record vouches for, the
    run's own (`_run_taxable._done`). One no record vouches for stays, the
    radar never reads it (the run's exit as before), and the filing commands
    refuse it, saying to move it out of work/: no run lists it (the
    re-check's 17)."""
    SAID = ("books in work/ that the last `tjs run` neither built nor listed: "
            "work/margin_gains_wash.json (an older taxjson's, or put back by hand) — "
            + MOVE_WASH)

    def setUp(self):
        super().setUp()
        self.run_ok()
        self.wash = self.root / "work" / "margin_gains_wash.json"

    def test_the_run_leaves_it(self):
        shutil.copyfile(self.root / "work" / "margin_gains.json", self.wash)
        self.assertIn(self.SAID, self.sum_refused())
        self.run_ok()
        self.assertTrue(self.wash.is_file())
        self.assertIn(self.SAID, self.sum_refused())
        # Moved out, as said: the run's books, clean.
        self.aside("work/margin_gains_wash.json")
        self.run_ok()
        self.assertEqual(self.figures(), (150.0, 150.0))

    def dated(self, later: int):
        """The wash file's time set `later` seconds after the plain gains'
        (before it when negative), well past the second of slack the stale
        check allows."""
        t = (self.root / "work" / "margin_gains.json").stat().st_mtime + later
        os.utime(self.wash, (t, t))

    def one_problem(self):
        """`unlisted-books` alone, in the views and run-clean, its cure the
        checklist's next step too (the last re-check's 4: `stale-gains`
        beside it, and a run as the next step)."""
        code, out, err = inproc(self.root, "list", "--json")
        self.assertEqual(json.loads(out)["books_state"]["problems"],
                         [{"kind": "unlisted-books", "text": self.SAID}])
        code, out, err = inproc(self.root, "checklist", "--run", "--only", "run-clean", "--json")
        doc = json.loads(out)
        step, = [s for s in doc["steps"] if s["id"] == "run-clean"]
        self.assertEqual(step["problems"], [{"kind": "unlisted-books", "text": self.SAID}])
        self.assertEqual(doc["next"]["do"], UNLISTED_BOOKS_DO, doc["next"])

    def test_one_the_radar_cannot_read(self):
        # The re-check's repro: the radar read it and the run stopped, exit
        # 1. Whichever of it and the plain gains is the newer, one problem.
        for later in (-10, 10):
            with self.subTest(wash_later_by=later):
                self.wash.write_text(ONLY_COPY)
                self.dated(later)
                self.assertIn(self.SAID, self.sum_refused())
                self.run_ok()
                self.assertEqual(self.wash.read_text(), ONLY_COPY)
                self.dated(later)
                self.one_problem()

    def test_a_newer_one_the_options_reports_would_read(self):
        # The last re-check's 5: newer than the plain gains, the covered-call
        # report read it and the run stopped, exit 1; it reads the plain
        # gains, as the radar does, and the run's exit is as before.
        self.wash.write_text('{"note": "only copy"}')
        self.dated(10 ** 6)
        self.run_ok()
        self.assertEqual(self.wash.read_text(), '{"note": "only copy"}')
        self.assertIn(MOVE_WASH, self.sum_refused())

    def run_reads_none(self, doc: dict):
        """The file holds `doc`, dated after the run's books: the run's
        exit, its closing summary and its words as before, the file
        unread and kept, and its cure is to move it out."""
        self.wash.write_text(json.dumps(doc))
        self.dated(10 ** 6)
        code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertNotIn("by hand", out + err)
        self.assertNotIn("did not converge", out + err)
        summary = json.loads((self.root / "reports" / "run_summary.json").read_text())
        self.assertEqual((summary["unknown_cost_sales"], summary["solver_not_converged"]),
                         ([], []))
        self.assertEqual(json.loads(self.wash.read_text()), doc)
        self.assertIn(MOVE_WASH, self.sum_refused())

    def test_one_the_closing_summary_would_read(self):
        # The last re-check's P2: the closing summary read its sale as one
        # of unknown cost ("report it by hand", and in run_summary.json).
        self.run_reads_none({"transactions": [], "manual_reporting_required": [
            {"date": "2025-04-07", "qty": 10, "proceeds": 250, "symbol": "ZZC",
             "currency": "CAD"}]})

    def test_one_the_solvers_check_would_read(self):
        # The last re-check's P2: the solver's check read its summary and
        # the run stopped, exit 1, saying the solver did not converge.
        self.run_reads_none({"transactions": [], "summary": {"wash_solver_converged": False}})

    def test_no_run_again_for_it(self):
        # The last re-check's P2 (case A): older than the books the run
        # writes, each run said it was stale, to run again, which never
        # cures it: the move instruction alone, every run.
        self.wash.write_text(ONLY_COPY)
        for _ in range(2):
            self.dated(-10)
            code, out, err = inproc_let_go(self.root, "run", "--no-input")
            self.assertEqual(code, 0, out[-2000:] + err[-2000:])
            self.assertNotIn("stale", out + err)
            self.assertIn(MOVE_WASH, " ".join((out + err).split()))
        self.one_problem()

    def test_a_partial_runs_check_and_then_a_full_run(self):
        # The last re-check's P2 (case B): with the list moved out, a run of
        # another account took the pass's check from the file's name and
        # kept it; a full run's own word on the account outlives it, so
        # the cure stays to move the file out, never a damaged list or a run.
        self.add_second()
        self.run_ok()
        self.aside("work/.deps/run.json")
        self.wash.write_text(ONLY_COPY)
        code, out, err = inproc_let_go(self.root, "run", "--no-input", "--account", "second")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        for _ in range(2):
            self.run_ok()
            self.assertIn(self.SAID, self.sum_refused())
            self.one_problem()
        self.aside("work/margin_gains_wash.json")
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def test_the_runs_readers_read_the_plain_gains(self):
        # One rule for every reader of the run's books (lib/report_model
        # `vouched_gains`): the plain gains for this file, the wash file once
        # a record vouches for it.
        # (the comparison's copy of the books' figures too)
        from taxjson.lib import compare
        from taxjson.lib import records as R
        from taxjson.lib import report_model as RM
        from taxjson.lib.project_layout import read_config_soft
        work = self.root / "work"
        cfg = read_config_soft(self.root)
        plain = compare.aggregates(self.root, cfg, warn_stale=False)
        self.assertEqual(plain["margin"]["realized"], 150.0)
        self.wash.write_text(ONLY_COPY)
        # (a wash file no stage of the project writes is served by no
        # reader, the views' resolver too: TJ-6219)
        self.assertEqual(RM.resolve_gains_files(work, warn_stale=False),
                         {"margin": work / "margin_gains.json"})
        self.assertEqual(RM.vouched_gains_files(work, warn_stale=False),
                         {"margin": work / "margin_gains.json"})
        self.assertEqual(compare.aggregates(self.root, cfg, warn_stale=False), plain)
        R.write_record(self.wash, {"out": R.sha256_file(self.wash), "inputs": {},
                                   "config": None, "code": "x"})
        self.assertEqual(RM.vouched_gains_files(work, warn_stale=False), {"margin": self.wash})
        self.assertNotEqual(compare.aggregates(self.root, cfg, warn_stale=False), plain)

    def test_with_the_list_moved_out(self):
        # The last re-check's 4: the run's list moved out, then the file put
        # there: the run records its own pass's word, no check the file's
        # name suggests, so its cure is to move it out, not a run.
        self.aside("work/.deps/run.json")
        self.wash.write_text(ONLY_COPY)
        for _ in range(2):
            self.run_ok()
            self.assertIn(self.SAID, self.sum_refused())
        self.aside("work/margin_gains_wash.json")
        self.run_ok()
        self.assertEqual(self.figures(), (150.0, 150.0))


class TestASecondExchangeTakenOut(_Project):
    """The last re-check's P2: a crypto account's second exchange taken out
    of the project (its table and its folder), and the record of the wash
    file their pass wrote moved out: the full run that follows moves that
    file aside and records its own check of the account (no check a run
    saved before stands in for it), so the filing commands read its books
    at once, as before; they refused them as a damaged list until one more
    run."""
    BETA = '[accounts.beta]\ntype = "taxable"\ncrypto = true\n'

    def test_its_books_read_at_once(self):
        self.edit_toml(lambda t: t + self.BETA)
        (self.root / "inputs" / "beta").mkdir(exist_ok=True)
        (self.root / "inputs" / "beta" / "t.tt").write_text(
            "BUYSELL 2025-02-03 10:00:00 ZZC 10 CAD 20 -200 0\n")
        self.run_ok()
        self.edit_toml(lambda t: t.replace(self.BETA, ""))
        self.aside("inputs/beta")
        self.aside("work/.deps/margin_gains_wash.json.json")
        self.run_ok()
        self.assertEqual(self.figures(), (150.0, 150.0))


class TestAnAccountTheRunSkipped(_Project):
    """The re-check's repro (7): margin's export taken out, the run skips it;
    an older list put back, or entries the sweep would take for no output,
    do not list its books (work/skipped_accounts.json: every book of an
    account the last run skipped is unlisted)."""

    def setUp(self):
        super().setUp()
        self.add_second()
        self.run_ok()
        self.assertEqual(self.figures(), (155.0, 155.0))

    def skipped(self):
        doc = json.loads((self.root / "work" / "skipped_accounts.json").read_text())
        self.assertEqual(doc["accounts"], ["margin"])

    def test_an_older_list_put_back(self):
        old = self.aside("work/.deps/run.json")
        self.aside("inputs/margin/trades.tt")
        self.assertIn(WARNED, self.run_ok())
        self.skipped()
        shutil.copyfile(old, self.root / "work" / ".deps" / "run.json")
        self.refused_everywhere(SAID)

    def test_entries_the_sweep_takes_for_none(self):
        self.aside("work/.deps")
        self.aside("inputs/margin/trades.tt")
        self.run_ok()
        self.skipped()
        for bad in ({"broker": "unknown"}, {"tag": ".."}):
            with self.subTest(bad):
                self.run_list(lambda inst: inst.update({
                    "work/margin_base.json": {"account": "margin", "row": "crypto_base", **bad},
                    "work/margin_gains.json": {"account": "margin", "row": "gains", **bad}}))
                self.refused_everywhere(SAID)


class TestAnEntryTheSweepTakesForNone(_Project):
    """An entry the sweep would take for no output (an export group that is
    none, a tag that is no part of a name, a .tt file on an account's book)
    lists nothing, as the sweep reads the list: its account's export there,
    a full run lists the book."""

    def test_refused(self):
        self.add_second()
        self.run_ok()
        for bad in ({"broker": "unknown"}, {"tag": ".."}, {"tt": "t.tt"}):
            with self.subTest(bad):
                self.run_list(lambda inst: inst.update({"work/second_gains.json": dict(
                    inst["work/second_gains.json"], **bad)}))
                self.refused_by([("sum",), ("form-export", "--form", "schedule3")],
                                "books in work/ that the last `tjs run` neither built nor "
                                "listed: work/second_gains.json (an older taxjson's, or put "
                                f"back by hand) — {A_FULL_RUN}")
                self.run_ok()
                self.assertEqual(self.figures(), (155.0, 155.0))


class TestAListThatContradictsItsChecks(_Project):
    """The re-check's repro (8): two crypto accounts, margin's wash file
    (its pass's) moved out and its one entry taken off the list, while the
    loss check beside the list names that file as the pass's: the list is
    damaged (no list), never one that says the pass wrote no wash file."""

    def test_refused(self):
        self.edit_toml(lambda t: t + '[accounts.beta]\ntype = "taxable"\ncrypto = true\n')
        (self.root / "inputs" / "beta").mkdir()
        (self.root / "inputs" / "beta" / "t.tt").write_text(
            "BUYSELL 2025-02-03 10:00:00 ZZC 10 CAD 20 -200 0\n")
        self.run_ok()
        self.assertEqual(self.figures()[1], 100.0)
        run = json.loads((self.root / "work" / ".deps" / "run.json").read_text())
        self.assertEqual(run["loss_checks"]["accounts"]["margin"]["tax_year"],
                         {"file": "margin_gains_wash.json", "check": "pass"})
        self.aside("work/margin_gains_wash.json")
        self.run_list(lambda inst: inst.pop("work/margin_gains_wash.json"))
        said = "books in work/ that no `tjs run` has listed: "
        self.refused_by([("sum",), ("form-export", "--form", "schedule3")], said)
        code, _out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, err[-1000:])
        self.assertFalse((self.root / "filed").exists()
                         and any((self.root / "filed").iterdir()))
        self.run_ok()
        self.assertEqual(self.figures()[1], 100.0)


class TestAGainsFileWithNoAccountName(_Project):
    """The re-check's repro (9): a gains file put back as `_gains.json` (no
    account before its suffix): the gains resolver, as the check of the
    books no run lists, takes it for no account's; every figure is the
    configured account's 5.00, gains-base's too."""

    def test_read_by_none(self):
        self.add_second()
        self.run_ok()
        gains = self.root / "work" / "margin_gains.json"
        saved, time = gains.read_bytes(), gains.stat().st_mtime
        self.aside("inputs/margin/trades.tt")
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", ""))
        self.run_ok()
        # With its own file time, as in TestAnAccountTakenOut.put_back: by the
        # clock, a put-back more than a second after the run (a loaded
        # machine) makes the other account's wash file stale (backlog TJ-6401).
        put = self.root / "work" / "_gains.json"
        put.write_bytes(saved)
        os.utime(put, (time, time))
        self.assertEqual(self.figures(), (5.0, 5.0))
        code, out, err = inproc(self.root, "gains-base", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertEqual(json.loads(out)["totals"]["filing"]["totals"]["gain"], 5.0)


class TestATtFileNamedAsABook(_Project):
    """The re-check's repro (10): an account's .tt file named gains.tt, or
    base.tt: its conversion (`margin_tt_gains.json`) is the .tt file's, as
    the list names it, never an account's book; the filing commands serve
    its figures, as before."""

    def test_its_conversion_is_no_book(self):
        # base.tt: its conversion's name is a base book's to run-clean's
        # check of removed accounts, which says it, as before.
        for name, said in (("gains.tt", []), ("base.tt", ["orphan-books"])):
            with self.subTest(name):
                self.setUp()
                self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", MARGIN))
                (self.root / "inputs" / "margin" / "trades.tt").unlink()
                (self.root / "inputs" / "margin" / name).write_text(GAIN_5)
                for _ in range(2):
                    self.run_ok()
                    code, out, err = inproc(self.root, "form-export", "--form", "schedule3",
                                            "--json")
                    self.assertEqual(code, 0, err[-1000:])
                    doc = json.loads(out)
                    self.assertEqual(doc["totals"]["gain_all"], 5.0)
                    self.assertEqual([p["kind"] for p in doc["books_state"]["problems"]], said)

    def test_a_locked_years_strict_rebuild(self):
        # The last re-check's 2: after `tjs clean` (no list), the run judges
        # the conversion by its own list: the filed year checked, twice.
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", MARGIN))
        (self.root / "inputs" / "margin" / "trades.tt").unlink()
        (self.root / "inputs" / "margin" / "gains.tt").write_text(GAIN_5)
        self.run_ok()
        code, out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        code, out, err = inproc(self.root, "clean", "--json")
        self.assertEqual(code, 0, err[-1000:])
        for _ in range(2):
            code, out, err = inproc_let_go(self.root, "run", "--no-input", "--strict")
            self.assertEqual(code, 0, out[-2000:] + err[-2000:])
            self.assertIn("filed 2025: OK", out + err)
            self.assertNotIn("neither built nor listed", out + err)


class TestAListThatIsALink(_Project):
    """The re-check's repro (16): the list a link to a copy of it: no reader
    follows it, the sweep and the run's record of its checks included, so the
    run removes none of margin's books and says so, and the filing commands
    refuse them."""

    def test_the_sweep_takes_none(self):
        self.add_second()
        self.run_ok()
        saved = self.aside("work/.deps/run.json")
        run = self.root / "work" / ".deps" / "run.json"
        run.symlink_to(saved)
        self.aside("inputs/margin/trades.tt")
        self.assertIn(WARNED, self.run_ok())
        for n in ("margin_base.json", "margin_gains.json"):
            self.assertTrue((self.root / "work" / n).is_file(), n)
        self.assertFalse(run.is_symlink())
        self.refused_everywhere(SAID)

    def test_an_older_taxjsons_files_stay(self):
        # The last re-check's P1: a list no reader takes (a link to a copy of
        # it, a folder, one of another shape, one that cannot be read) is no
        # first run's, whatever the run's passes write at its place: the run
        # keeps what an older taxjson kept beside the records, as before.
        # With none there, the first run that lists removes them.
        self.run_ok()
        run = self.root / "work" / ".deps" / "run.json"
        legacy = [self.root / "work" / ".deps" / "personal.bump",
                  self.root / "work" / ".project_maps_applied"]

        def linked():
            os.replace(run, self.tmp / "saved.json")
            run.symlink_to(self.tmp / "saved.json")

        def folder():
            run.unlink()
            run.mkdir()
            self.addCleanup(lambda: run.is_dir() and os.rmdir(run))

        def unreadable():
            run.chmod(0)
            self.addCleanup(lambda: run.exists() and run.chmod(0o600))

        for name, reject in (("a link", linked),
                             ("another shape", lambda: run.write_text(
                                 '{"format": 2, "instances": []}')),
                             ("unreadable", unreadable), ("a folder", folder)):
            with self.subTest(name):
                for p in legacy:
                    p.write_text("my own notes\n")
                reject()
                self.run_ok()
                self.assertEqual([p.read_text() for p in legacy], ["my own notes\n"] * 2)
        run.rmdir()
        for p in legacy:
            p.write_text("my own notes\n")
        self.run_ok()
        self.assertEqual([p.exists() for p in legacy], [False, False])


class TestTheRunsCheckOfTheFiledYears(_Project):

    def test_a_year_of_books_no_run_lists(self):
        self.add_second()
        self.run_ok()
        code, _out, err = inproc_let_go(self.root, "close-year", "--yes", "--force")
        self.assertEqual(code, 0, err[-2000:])
        self.aside("work/.deps/run.json")
        self.aside("inputs/margin/trades.tt")
        not_checked = ("filed 2025 could not be checked: its books include "
                       f"{BOOKS}, which the run neither built nor listed")
        err = self.run_ok()
        self.assertIn(not_checked, err)
        self.assertNotIn("filed 2025: OK", err)
        code, out, err = inproc(self.root, "check-filed")
        self.assertEqual(code, 1, out[-2000:] + err[-2000:])
        self.assertIn(SAID, err)
        code, out, err = inproc_let_go(self.root, "run", "--no-input", "--strict")
        self.assertEqual(code, 1, out[-2000:] + err[-2000:])
        self.assertIn(not_checked, err)

    def test_a_removed_accounts_gains_put_back(self):
        # The re-check's repro (15): no base book of margin, so no account
        # of the recompute's; the year is not checked all the same.
        self.add_second()
        self.run_ok()
        saved = self.aside("work/margin_gains.json")
        self.aside("inputs/margin/trades.tt")
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", ""))
        self.run_ok()
        code, _out, err = inproc_let_go(self.root, "close-year", "--yes")
        self.assertEqual(code, 0, err[-2000:])
        shutil.copy2(saved, self.root / "work" / "margin_gains.json")
        not_checked = ("filed 2025 could not be checked: its books include "
                       "work/margin_gains.json, which the run neither built nor listed")
        err = self.run_ok()
        self.assertIn(not_checked, err)
        self.assertNotIn("filed 2025: OK", err)
        code, out, err = inproc(self.root, "check-filed")
        self.assertEqual(code, 1, out[-2000:] + err[-2000:])
        code, out, err = inproc_let_go(self.root, "run", "--no-input", "--strict")
        self.assertEqual(code, 1, out[-2000:] + err[-2000:])
        self.assertIn(not_checked, err)

    def test_the_removed_accounts_warning(self):
        # Its advice is the refusal's (the re-check's 15).
        self.add_second()
        self.run_ok()
        self.aside("work/.deps")
        self.aside("inputs/margin/trades.tt")
        self.edit_toml(lambda t: t.replace(MARGIN + "crypto = true\n", ""))
        err = self.run_ok()
        self.assertIn("work/ carries artifacts for account(s) not in taxjson.toml: margin", err)
        self.assertIn("No run lists their books: the views still count them and the filing "
                      "commands refuse them until you name margin in taxjson.toml again with "
                      "its export in inputs/margin, or move the books out of work/, then "
                      "`tjs run`.", err)
        self.assertNotIn("Delete work/<name>_*", err)


class TestTwoProblemsEachWithItsCure(_Project):

    def test_the_next_step_says_both(self):
        # The review's repro: an empty account beside the books no run lists.
        self.add_second()
        self.edit_toml(lambda t: t + '[accounts.idle]\ntype = "taxable"\n')
        (self.root / "inputs" / "idle").mkdir()
        self.run_ok()
        self.aside("work/.deps/run.json")
        self.aside("inputs/margin/trades.tt")
        self.run_ok()
        code, out, err = inproc(self.root, "checklist", "--run", "--only", "run-clean", "--json")
        self.assertEqual(code, 1, err[-1000:])
        doc = json.loads(out)
        step, = [s for s in doc["steps"] if s["id"] == "run-clean"]
        self.assertEqual([p["kind"] for p in step["problems"]],
                         ["no-activity-input", "unlisted-books"])
        self.assertEqual(doc["next"]["do"], f"{NO_ACTIVITY_INPUT_DO}; {UNLISTED_BOOKS_DO}")


class TestTheListsOneReader(unittest.TestCase):
    """lib/records `run_instances`, the one reader of the list, the sweep's
    (pipeline/stage_table `last_run`) and the filing checks': an entry of
    another shape lists nothing, and a book is listed only as its account's,
    by a row that writes it."""

    def test_its_entries(self):
        from taxjson.lib.records import run_instances
        from taxjson.lib.report_model import unlisted_books, wash_written
        from taxjson.pipeline.stage_table import last_run
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            (work / ".deps").mkdir(parents=True)
            self.assertIsNone(run_instances(work))
            good = {"row": "gains", "account": "a", "broker": None, "tt": None, "tag": None}
            (work / ".deps" / "run.json").write_text(json.dumps({"format": 2, "instances": {
                "work/a_gains.json": good, "work/a_base.json": None,
                "work/a_gains_wash.json": {"row": 7, "account": "a"},
                "work/b_gains.json": good, "work/c_base.json": good, "../x": good}}))
            self.assertEqual(run_instances(work), {
                "work/a_gains.json": good, "work/a_base.json": None,
                "work/a_gains_wash.json": None, "work/b_gains.json": good,
                "work/c_base.json": good})
            self.assertEqual(sorted(last_run(work)),
                             ["work/a_gains.json", "work/b_gains.json", "work/c_base.json"])
            for n in ("a_base.json", "a_gains.json", "a_gains_wash.json", "b_gains.json",
                      "c_base.json", "a_raw_gains.json", ".blend_gains_wash.json"):
                (work / n).write_text("{}")
            # a's base and wash entries damaged, b's names a, c's a row
            # that does not write a base book.
            self.assertEqual(unlisted_books(work, ["a"]), {
                "a": ["a_base.json", "a_gains_wash.json"], "b": ["b_gains.json"],
                "c": ["c_base.json"]})
            self.assertIsNone(wash_written(work, "a"))
            self.assertIs(wash_written(work, "b"), False)
            # JSON nested too deeply, or a link at the list's place: no list.
            run = work / ".deps" / "run.json"
            run.write_text('{"format": 2, "instances": ' + "[" * 12500 + "]" * 12500 + "}")
            self.assertIsNone(run_instances(work))
            self.assertEqual(last_run(work), {})
            elsewhere = Path(td) / "elsewhere.json"
            elsewhere.write_text(json.dumps({"format": 2, "instances": {
                "work/b_gains.json": good}}))
            run.unlink()
            run.symlink_to(elsewhere)
            self.assertIsNone(run_instances(work))
            # Its checks too, for every reader (lib/records `run_doc`).
            from taxjson.lib.records import run_doc
            from taxjson.lib.report_model import _run_doc
            self.assertEqual((run_doc(work), _run_doc(work), last_run(work)), ({}, {}, {}))

    def test_the_names_a_reader_finds_books_by(self):
        """One discovery for the gains resolver and the check of the books
        no run lists (lib/report_model `book_account`): never a name with no
        account, a native book's derivative, a pass's dot-file, or a .tt
        file's conversion the list names as one."""
        from taxjson.lib.report_model import book_names, resolve_gains_files
        conv = {"row": "tt", "account": "m", "broker": None, "tt": "gains.tt", "tag": None}
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            (work / ".deps").mkdir(parents=True)
            for n in ("_gains.json", "_base.json", "m_gains.json", "m_tt_gains.json",
                      "n_tt_gains.json", "m_raw_gains.json", ".blend_gains.json"):
                (work / n).write_text("{}")
            (work / ".deps" / "run.json").write_text(json.dumps({"format": 2, "instances": {
                "work/m_tt_gains.json": conv,
                # a conversion of another .tt file's name: no such one
                "work/n_tt_gains.json": dict(conv, account="n", tt="other.tt")}}))
            self.assertEqual(book_names(work), ["m", "n_tt"])
            self.assertEqual(sorted(resolve_gains_files(work, warn_stale=False)), ["m", "n_tt"])

    def test_a_listing_of_a_book_is_one_the_sweep_takes(self):
        """lib/records `lists_book` and `lists_conversion` accept an entry
        only when the sweep (pipeline/stage_table `derived`) takes it for
        that very file, over every row and a range of fields."""
        import itertools
        import os
        from taxjson.lib.records import lists_book, lists_conversion
        from taxjson.lib.report_model import BOOK_ROWS
        from taxjson.pipeline.stage_table import TABLE, derived
        work = Path("work")
        fields = {"account": ["m", "", "..", "a/b", None, 7],
                  "broker": [None, "questrade", "unknown", ".."],
                  "tt": [None, "x.tt", "gains.tt", ".."],
                  "tag": [None, "t", "..", ""]}
        took = 0
        for row in [*TABLE, "nope", None]:
            for vals in itertools.product(*fields.values()):
                ident = {"row": row, **dict(zip(fields, vals))}
                for suf, rows in BOOK_ROWS.items():
                    if lists_book(ident, "m", rows):
                        took += 1
                        self.assertEqual(derived(work, ident),
                                         Path(os.path.abspath(f"work/m{suf}")), ident)
                for name in ("m_tt_x.json", "m_tt_gains.json"):
                    if lists_conversion(ident, name):
                        took += 1
                        self.assertEqual(derived(work, ident),
                                         Path(os.path.abspath(f"work/{name}")), ident)
        self.assertGreater(took, 0)


if __name__ == "__main__":
    unittest.main()
