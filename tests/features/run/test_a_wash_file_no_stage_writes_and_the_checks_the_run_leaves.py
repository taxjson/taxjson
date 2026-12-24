"""A wash file in work/ that no stage of the project writes (a lone crypto
account's: its own engine pass is the whole check) is read by no reader: the
views read the account's plain gains and the timeline beside them, as the
run's readers do, with their figures and exit codes as without the file, and
the filing commands refuse it, naming its cure (TJ-6219). The run's readers
say nothing of a wash file they do not read, so the first full run after a
partial one gives the cure, to move it out of work/, never "run a full `tjs
run`", whatever the file's time (TJ-6220). A full run records what checked
each account's gains again once its sweep has moved what the run does not
build, so its record is of the files as it leaves them: a second exchange
taken out reads `wash-adjusted` at once (TJ-6221), and an exchange skipped
for no input leaves no check of a wash file the sweep took, so the other
account's books stay listed (TJ-6222). Before, each of these lasted until one
more run, and the views read the hand-placed file. Synthetic data only:
made-up tickers, amounts under 1,000."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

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
BETA = '[accounts.beta]\ntype = "taxable"\ncrypto = true\n'
BETA_BUY = "BUYSELL 2025-02-03 10:00:00 ZZC 10 CAD 20 -200 0\n"
MOVE_WASH = ("move work/margin_gains_wash.json out of work/ (no stage of this project "
             "writes it), then `tjs run`")
# A hand-placed file with a sale to report by hand (backlog's repro).
MANUAL = {"transactions": [], "manual_reporting_required": [
    {"date": "2025-04-07", "qty": 10, "proceeds": 250, "symbol": "ZZC", "currency": "CAD"}]}
ONLY_COPY = '{"transactions": [], "note": "only copy"}'
# The views the backlog names, each with --json.
VIEWS = (("list", "--date", "2025-02-03"), ("list",), ("stats",), ("win-rates",),
         ("winners",), ("wash-sales",), ("sanity",), ("audit",))


class _Project(unittest.TestCase):
    ACCOUNTS = {"margin": "taxable", "second": "taxable"}
    FILES = {"margin/trades.tt": COIN_150}

    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = accounts_files_project(
            self.tmp / "p", accounts=self.ACCOUNTS,
            files=self.FILES,
            settings='local_timezone = "America/Toronto"\nprovince = "ON"')
        self.edit_toml(lambda t: t.replace(MARGIN, MARGIN + "crypto = true\n")
                       .replace(SECOND, ""))
        self.wash = self.root / "work" / "margin_gains_wash.json"

    def edit_toml(self, edit):
        toml = self.root / "taxjson.toml"
        toml.write_text(edit(toml.read_text()))

    def run_ok(self, *args):
        code, out, err = inproc_let_go(self.root, "run", "--no-input", *args)
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return " ".join((out + err).split())

    def aside(self, rel: str) -> Path:
        to = self.tmp / "aside" / rel.replace("/", "_")
        to.parent.mkdir(exist_ok=True)
        shutil.move(str(self.root / rel), str(to))
        return to

    def view(self, *argv):
        code, out, err = inproc(self.root, *argv, "--json")
        self.assertEqual(code, 0, f"{argv}: {err[-1500:]}")
        return json.loads(out)

    def sum_doc(self):
        code, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        return json.loads(out)

    def schedule3(self) -> float:
        code, out, err = inproc(self.root, "form-export", "--form", "schedule3", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["gain_all"]

    def problems(self):
        return [p["kind"] for p in self.view("list")["books_state"]["problems"]]


class TestTheViewsBesideAWashFileNoStageWrites(_Project):
    """The backlog's repro (TJ-6219): a lone crypto account, a wash file put
    in work/ after a run. Before: `tjs list --date` exit 1 asking for a wash
    timeline, `tjs audit` exit 1 comparing 150.00 with 0, `tjs winners` 0
    for 150.00; with text that is no JSON, every view exit 2."""

    def setUp(self):
        super().setUp()
        self.run_ok()
        self.before = {argv: self.view(*argv) for argv in VIEWS}

    def figures(self):
        """The views exit 0 with the plain gains' figures, `unlisted-books`
        in their `books_state`."""
        held = self.view("list", "--date", "2025-02-03")
        self.assertEqual([(r["symbol"], r["qty"], r["cost"]) for r in held["rows"]],
                         [("ZZC", 10.0, 100.0)])
        audit = self.view("audit")
        self.assertEqual([(e["tie_out"]["pipeline_gain"], e["tie_out"]["ties"])
                          for e in audit["events"]], [(150.0, True)])
        self.assertEqual(self.view("winners")["total_gain"], 150.0)
        for argv in VIEWS:
            with self.subTest(argv):
                doc = self.view(*argv)
                self.assertIn("unlisted-books",
                              [p["kind"] for p in doc["books_state"]["problems"]])

    def test_a_newer_file_with_a_sale_to_report_by_hand(self):
        self.wash.write_text(json.dumps(MANUAL))
        os.utime(self.wash, (1893456000, 1893456000))
        self.run_ok()
        self.figures()
        self.assertEqual(self.wash.read_text(), json.dumps(MANUAL))

    def test_text_that_is_no_json(self):
        self.wash.write_text("my own notes")
        self.run_ok()
        self.figures()

    def test_the_figures_as_without_it(self):
        # Every view's document but its books_state as without the file.
        self.wash.write_text(ONLY_COPY)
        self.run_ok()
        for argv in VIEWS:
            with self.subTest(argv):
                doc, was = self.view(*argv), dict(self.before[argv])
                doc.pop("books_state"), was.pop("books_state")
                self.assertEqual(doc, was)
        # Moved out, as said: clean, the same figures.
        self.aside("work/margin_gains_wash.json")
        self.run_ok()
        self.assertEqual(self.schedule3(), 150.0)


class TestTheFirstFullRunAfterAPartialOne(_Project):
    """The backlog's repro (TJ-6220): the list moved out, the wash file put
    there, a run of another account, then full runs: the first said the file
    was stale and to run a full `tjs run`; only the next said to move it."""

    def setUp(self):
        super().setUp()
        self.edit_toml(lambda t: t + SECOND)
        (self.root / "inputs" / "second" / "t.tt").write_text(GAIN_5)
        self.run_ok()

    def test_the_cure_at_once(self):
        self.aside("work/.deps/run.json")
        self.wash.write_text(ONLY_COPY)
        # Older than the books the partial run writes (the backlog's two
        # seconds' wait), so stale by its time.
        t = (self.root / "work" / "margin_gains.json").stat().st_mtime - 3600
        os.utime(self.wash, (t, t))
        self.run_ok("--account", "second")
        for _ in range(2):
            said = self.run_ok()
            self.assertNotIn("stale", said)
            self.assertNotIn("run a full", said)
            self.assertIn(MOVE_WASH, said)
            self.assertEqual(self.problems(), ["unlisted-books"])
        self.aside("work/margin_gains_wash.json")
        said = self.run_ok()
        self.assertNotIn("margin_gains_wash", said)
        self.assertEqual(self.schedule3(), 155.0)

    def test_a_file_dated_after_the_books(self):
        # No word at all, before: a run says its cure.
        self.wash.write_text(ONLY_COPY)
        os.utime(self.wash, (1893456000, 1893456000))
        said = self.run_ok()
        self.assertIn(MOVE_WASH, said)
        self.assertNotIn("stale", said)


class TestASecondExchange(_Project):
    """margin and beta, two taxable crypto accounts: their pass across
    accounts writes each one's wash file."""

    ACCOUNTS = {"margin": "taxable", "second": "taxable", "beta": "taxable"}
    FILES = {"margin/trades.tt": COIN_150, "beta/t.tt": BETA_BUY}

    def setUp(self):
        super().setUp()
        self.edit_toml(lambda t: t.replace('[accounts.beta]\ntype = "taxable"\n', BETA))
        self.run_ok()
        self.assertTrue(self.wash.is_file())

    def test_taken_out(self):
        # TJ-6221: its table and folder out, the record of margin's wash file
        # moved out. Before: `pre-wash` until one more run.
        self.edit_toml(lambda t: t.replace(BETA, ""))
        self.aside("inputs/beta")
        self.aside("work/.deps/margin_gains_wash.json.json")
        self.run_ok()
        doc = self.sum_doc()
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        self.assertEqual(doc["basis"], "wash-adjusted")
        self.assertEqual(self.schedule3(), 150.0)

    def test_skipped_for_no_input(self):
        # TJ-6222: beta's export moved out, its table and every record kept.
        # Before: the list read as damaged, margin's three books named.
        self.aside("inputs/beta/t.tt")
        self.run_ok()
        state = self.view("list")["books_state"]
        self.assertEqual([p["kind"] for p in state["problems"]], ["no-activity-input"])
        self.assertIn("beta", state["problems"][0]["text"])
        self.assertNotIn("margin", state["problems"][0]["text"])


if __name__ == "__main__":
    unittest.main()
