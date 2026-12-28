"""A pool whose units are not its accounts' sum is an advisory in `--json`
only (backlog TJ-6124; CA-CORP-12).

The run says it already (the pass's "blended ZZQ.TO holds 25.7 but the
per-account split accounts for only 0 — 25.7 short"), with the books read
ready. `tjs sum --json`, `tjs estimate --json` and `tjs form-export --json`
now carry it as a `pool-gap` entry of `readiness.advisories`, beside a
`split-reading` one: `complete`, `issues`, every exit code and every line
of text are as without them, and no `! ` line or closing line says it
(lib/readiness `other_reading_advisories`). The readers read the run's
state alone: a note of the base's that `tjs sum`, `tjs estimate` and `tjs
amt` say is said as before (TJ-6145's final review, P1-1).

Made-up tickers and accounts; amounts under 1,000.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tax_rules import rule
from taxjson.rules import ids as R
from _support.corp_split_books import mine_out, run_books

NEW = ("split-reading", "pool-gap")
COMMANDS = (("sum", "--json"), ("sum",), ("estimate", "--province", "ON", "--json"),
            ("estimate", "--province", "ON"), ("form-export", "--json"), ("form-export",),
            ("t1135", "--json"), ("checklist",), ("sum", "@100"), ("estimate", "--province", "ON",
                                                                   "@100"))

# TJ-6145's books: the pool keeps 25.7 units no account holds.
POOL_GAP = {"aaa/a.tt": "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 25 CAD 10 -250 0\n"
                        "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.48\n"
                        "BUYSELL 2025-03-03 10:00:00 ZZQ.TO -37 CAD 8 296 0\n",
            "bbb/b.tt": "BUYSELL 2025-01-09 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
                        "SPLIT 2025-02-03 00:00:00 ZZQ.TO ZZQ.TO 1.5\n"
                        "BUYSELL 2025-03-03 10:00:00 ZZQ.TO -15 CAD 8 120 0\n"}
SPLIT_LINE = "! splits of 1 security booked on one of two readings the rows allow"
# A reverse split and a ticker change on one day, two rows in aaa and one in bbb: the pool keeps
# other units than its accounts' sum, and no split reading is said.
GAP_ONLY = {"aaa/a.tt": "BUYSELL 2025-01-06 10:00:00 ZZQ.TO 25 CAD 9 -225 0\n"
                        "SPLIT 2025-02-11 00:00:00 ZZQ.TO ZZQ.TO 0.5\n"
                        "SPLIT 2025-02-11 00:00:00 ZZQ.TO ZZR.TO 1\n"
                        "BUYSELL 2025-02-15 10:00:00 ZZR.TO -12.5 CAD 25.01 312.62 0\n",
            "bbb/b.tt": "BUYSELL 2025-01-07 10:00:00 ZZQ.TO 27 CAD 10 -270 0\n"
                        "SPLIT 2025-02-11 00:00:00 ZZQ.TO ZZR.TO 0.481481481\n"
                        "BUYSELL 2025-02-16 10:00:00 ZZR.TO -5 CAD 32 160 0\n"}

# TJ-6145's final review, P1-1 (made up): a split copied on three dates across two accounts, beside a
# ticker change with trades. `tjs sum --json`, `tjs estimate --json` and `tjs amt` say two notes of the
# base's that the split is booked on two dates; the check has nothing to say.
NOTES = {"margin/margin.tt": "OPENING 2023-02-11 ZZQ.TO 10 cost=unknown\n"
                             "SPLIT 2023-02-17 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"
                             "SPLIT 2023-02-19 00:00:00 ZZQ.TO ZZQM.TO 1\n"
                             "SPLIT 2023-02-23 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"
                             "BUYSELL 2023-05-08 09:30:00 ZZQM.TO -0.1 CAD 11 1.1 0\n",
         "qt-usd/qt-usd.tt": "SPLIT 2023-02-11 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"
                             "SPLIT 2023-02-17 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"
                             "OPENING 2023-02-17 ZZQ.TO 10 cost=unknown\n"
                             "BUYSELL 2023-02-24 15:59:59 ZZQM.TO 6 CAD 9 -54 0 traded=2023-02-23\n"
                             "SPLIT 2023-02-26 00:00:00 ZZQ.TO ZZQM.TO 1\n",
         "qt-usd/qt-usd_corp.tt": "SPLIT 2023-02-25 00:00:00 ZZQ.TO ZZQ.TO 0.1\n"}
NOTE = "note: split ZZQ.TO x0.1 is booked on two dates "
NOTE_DAYS = ("(2023-02-11 and 2023-02-17)", "(2023-02-17 and 2023-02-23)")


def mine_gone(on, off):
    """stderr with the split readings' warning taken out (`tjs sum`'s and
    `tjs estimate`'s in the captured, whole view) is the other's."""
    return on == off or mine_out(on).strip("\n") == off.strip("\n")


def _without():
    return mock.patch("taxjson.lib.readiness.other_reading_advisories",
                      lambda *a, **k: [])


def _new(doc):
    return [a for a in (doc.get("readiness") or {}).get("advisories") or []
            if a.get("kind") in NEW]


def _base(doc):
    doc = json.loads(json.dumps(doc))
    r = doc.get("readiness") or {}
    if "advisories" in r:
        keep = [a for a in r["advisories"] if a.get("kind") not in NEW]
        if keep:
            r["advisories"] = keep
        else:
            del r["advisories"]
    return doc


def _views(files):
    """Each command's (exit code, stdout, stderr) with the advisories read
    and without them, over one project's books."""
    from _support.cli_inproc import inproc
    got = {}

    def keep(root):
        for argv in COMMANDS:
            # ("@100": at a terminal's width, the default view's `! ` lines)
            env = {"TAXJSON_WIDTH": "100"} if "@100" in argv else None
            args = [a for a in argv if a != "@100"]
            on = inproc(root, *args, env=env)
            with _without():
                off = inproc(root, *args, env=env)
            got[argv] = (on, off)
    r = run_books(files, keep=keep)
    return r, got


class TestAdvisoriesOnly(unittest.TestCase):

    def _same(self, got, extra_text=()):
        for argv, ((c1, o1, e1), (c2, o2, e2)) in got.items():
            with self.subTest(argv):
                self.assertEqual(c1, c2)
                if "--json" in argv:
                    d1, d2 = json.loads(o1), json.loads(o2)
                    self.assertEqual(_base(d1), d2)
                else:
                    lines = [x for x in o1.split("\n") if not x.startswith(extra_text)] \
                        if extra_text else o1.split("\n")
                    self.assertEqual("\n".join(lines), o2)
                self.assertTrue(mine_gone(e1, e2), f"{e1}\n----\n{e2}")

    @rule(R.CA_CORP_12)
    def test_a_pool_gap(self):
        """TJ-6124: the pool gap an advisory beside the split reading; the
        text a `! ` line for the split reading alone."""
        r, got = _views(POOL_GAP)
        self.assertEqual(r.code, 0)
        doc = json.loads(got[("sum", "--json")][0][1])
        self.assertEqual([a["kind"] for a in _new(doc)], ["split-reading", "pool-gap"])
        (gap,) = [a for a in _new(doc) if a["kind"] == "pool-gap"]
        self.assertEqual(gap["symbol"], "ZZQ.TO")
        self.assertTrue(gap["detail"].startswith(
            "blended ZZQ.TO holds 25.7 but the per-account split accounts for only 0 — "
            "25.7 short"), gap["detail"])
        self.assertEqual((doc["readiness"]["complete"], doc["readiness"]["issues"]),
                         (True, []))
        fe = json.loads(got[("form-export", "--json")][0][1])
        self.assertEqual([a["kind"] for a in _new(fe)], ["split-reading", "pool-gap"])
        est = json.loads(got[("estimate", "--province", "ON", "--json")][0][1])
        self.assertEqual([a["kind"] for a in _new(est)], ["split-reading", "pool-gap"])
        text = got[("sum", "@100")][0][1]
        self.assertEqual([x for x in text.split("\n") if x.startswith("! ")
                          and "readings" in x],
                         [f"{SPLIT_LINE} — tjs sum --details"])
        self.assertNotIn("per-account", text)
        # (one command after the dash in every text view that carries the line)
        for argv in (("estimate", "--province", "ON", "@100"), ("form-export",)):
            c, o, e = got[argv][0]
            self.assertEqual([x for x in (o + e).split("\n") if x.startswith("! ")
                              and "readings" in x], [f"{SPLIT_LINE} — tjs sum --details"], argv)
        self._same(got, extra_text=(SPLIT_LINE,))

    @rule(R.CA_CORP_12)
    def test_account_names_holding_gains(self):
        """Accounts named a_gains_x and b_gains_y: `tjs form-export` reads
        each gains file's account whole (the `_gains_wash.json` it ends in
        cut), and says what `tjs sum` says."""
        from _support.cli_inproc import inproc
        files = {k.replace("aaa/", "a_gains_x/").replace("bbb/", "b_gains_y/"): v
                 for k, v in POOL_GAP.items()}
        got = {}

        def keep(root):
            for argv in (("sum", "--json"), ("form-export", "--json"), ("form-export",)):
                got[argv] = inproc(root, *argv)
        r = run_books(files, keep=keep)
        self.assertEqual(r.code, 0)
        said = {argv: [a["kind"] for a in _new(json.loads(got[argv][1]))]
                for argv in (("sum", "--json"), ("form-export", "--json"))}
        self.assertEqual(said[("form-export", "--json")], ["split-reading", "pool-gap"])
        self.assertEqual(said[("sum", "--json")], said[("form-export", "--json")])
        c, o, e = got[("form-export",)]
        self.assertIn(f"{SPLIT_LINE} — tjs sum --details", (o + e).split("\n"))

    @rule(R.CA_CORP_12)
    def test_a_pool_gap_alone_is_kept(self):
        """TJ-6124 with no split reading to say: the run keeps the gap
        (round 2's P1-1: a pool gap is something to say), and `tjs sum
        --json` reads its advisory."""
        r = run_books(GAP_ONLY)
        self.assertEqual(r.code, 0)
        self.assertEqual([a["kind"] for a in r.advisories if a["kind"] in NEW], ["pool-gap"])
        self.assertEqual((r.state["passes"]["blend"]["readings"], r.summary), ([], "absent"))
        self.assertNotIn("split rows of", r.out + r.err)


class _Own(Exception):
    """An error class of taxjson's own kind: one deriving straight from
    Exception, as base code the readers call may raise."""


class TestAFaultReadingThemIsNone(unittest.TestCase):
    """The state's record check raising an error of taxjson's own kind
    part-way: each command as without the advisories, its exit code too
    (the readers never stop a command)."""

    READERS = (("sum", "--json"), ("sum",), ("estimate", "--province", "ON", "--json"),
               ("form-export", "--json"), ("form-export",))

    def test_the_readers_say_nothing(self):
        from _support.cli_inproc import inproc
        from taxjson.lib import records
        real = records.vouched

        def vouched(path, *a, **k):
            if Path(path).name == "split_readings.state":
                raise _Own("made-up fault")
            return real(path, *a, **k)
        got = {}

        def keep(root):
            for argv in self.READERS:
                with mock.patch.object(records, "vouched", vouched):
                    on = inproc(root, *argv)
                with _without():
                    off = inproc(root, *argv)
                got[argv] = (on, off)
        run_books(POOL_GAP, keep=keep)
        self.assertEqual(len(got), len(self.READERS))
        for argv, (on, off) in got.items():
            with self.subTest(argv):
                self.assertEqual(on, off)
                self.assertEqual(on[0], 0, on[2])

    def test_the_advisories_raise(self):
        """lib/split_readings' advisories of the state, or lib/readiness
        `other_reading_advisories`' reading of them, raising an error of
        taxjson's own kind: as without."""
        from _support.cli_inproc import inproc

        def boom(*a, **k):
            raise _Own("made-up fault")
        got = {}

        def keep(root):
            for where in ("taxjson.lib.split_readings._advisories",
                          "taxjson.lib.split_readings.advisories"):
                for argv in self.READERS:
                    with mock.patch(where, boom):
                        on = inproc(root, *argv)
                    with _without():
                        off = inproc(root, *argv)
                    got[(where, argv)] = (on, off)
        run_books(POOL_GAP, keep=keep)
        self.assertEqual(len(got), 2 * len(self.READERS))
        for key, (on, off) in got.items():
            with self.subTest(key):
                self.assertEqual(on, off)

    def test_the_state_read_and_its_advisories_give_none(self):
        """lib/split_readings `read_state` and `advisories` themselves, for
        a reader that calls them outside lib/readiness: the record check
        raising taxjson's own kind of error gives no state, and a reading
        that raises it part-way through gives no advisories."""
        from taxjson.lib import records
        from taxjson.lib import split_readings as SR

        def vouched(*a, **k):
            raise _Own("made-up fault")

        class _Reading(dict):
            def get(self, *a, **k):
                raise _Own("made-up fault")
        got = {}

        def keep(root):
            work = Path(root) / "work"
            doc = SR.read_state(work)
            with mock.patch.object(records, "vouched", vouched):
                got["read"] = SR.read_state(work)
            got["doc"] = doc
        run_books(POOL_GAP, keep=keep)
        self.assertIsNotNone(got["doc"])
        self.assertIsNone(got["read"])
        self.assertTrue(SR.advisories(got["doc"]))
        tag = sorted(got["doc"]["passes"])[0]
        bad = json.loads(json.dumps(got["doc"]))
        bad["passes"][tag]["readings"] = [{"head": "ZZQ.TO: made-up"}, _Reading()]
        self.assertEqual(SR.advisories(bad), [])

class TestTheBaseNotesAreSaid(unittest.TestCase):
    """The readers of the check read its state alone, and the check walks
    the books with the base's notes off: a note of the base's said once a
    process is said as without the check, and the process-wide say-once
    sets (lib/once) are as they were after each (TJ-6145's final review,
    P1-1 and P3-7)."""

    def _project(self, td):
        from taxjson.lib import markets
        from _support.suite_projects import accounts_files_project
        root = accounts_files_project(Path(td, "p"), year=2024, files=NOTES,
                                      settings='province = "ON"',
                                      accounts={"qt-usd": "taxable", "margin": "taxable"})
        (root / "ticker.map").write_text("# a made-up map\n\nSIMILAR ZZQ.TO ZZQZ.TO\n")
        environ = {k: v for k, v in os.environ.items() if k != markets.ENV_TICKER_MAP}
        return root, (mock.patch.object(markets, "_EXPLICIT_MAP", None),
                      mock.patch.dict(os.environ, environ, clear=True))

    @rule(R.CA_CORP_12)
    def test_sum_estimate_and_amt_say_the_base_notes(self):
        from _support.cli_inproc import inproc, inproc_let_go
        with tempfile.TemporaryDirectory() as td:
            root, (m1, m2) = self._project(td)
            with m1, m2:
                code, out, err = inproc_let_go(root, "run", "--no-input")
                self.assertEqual(code, 0, err)
                self.assertFalse((root / "work" / "split_readings.state").exists())
                for argv in (("sum", "--json"), ("estimate", "--json"), ("amt",)):
                    with self.subTest(argv):
                        on = inproc(root, *argv)
                        with _without():
                            off = inproc(root, *argv)
                        self.assertEqual(on, off)
                        self.assertEqual(on[0], 0, on[2])
                        notes = [x for x in on[2].split("\n") if x.startswith(NOTE)]
                        self.assertEqual([d for d in NOTE_DAYS if any(d in x for x in notes)],
                                         list(NOTE_DAYS), on[2])

    @rule(R.CA_CORP_12)
    def test_the_check_and_its_reader_leave_the_say_once_sets(self):
        from taxjson.cli import other_readings
        from taxjson.lib import once
        from taxjson.lib import split_readings as SR
        from _support.cli_inproc import inproc_let_go
        with tempfile.TemporaryDirectory() as td:
            root, (m1, m2) = self._project(td)
            with m1, m2:
                code, _out, err = inproc_let_go(root, "run", "--no-input")
                self.assertEqual(code, 0, err)
                work = root / "work"
                # (each set empty, as a command starts: nothing marked said after)
                once.forget_all()
                self.assertEqual(SR.analyze(work, "blend", ["qt-usd", "margin"], None, False), [])
                other_readings._other_reading_check(work, None, {}, False, [], "tjs sum")
                self.assertEqual([x for x in once._SETS if x], [])


class TestAReportOfSomeAccounts(unittest.TestCase):
    """`tjs sum ACCOUNT`, `tjs form-export ACCOUNT` (`accounts`): a split
    reading that names none of the report's accounts is left out; one that
    names any of them, and a pool gap (the pass's, of the pool the accounts
    share), stay."""

    def test_a_reading_of_other_accounts_is_left_out(self):
        from taxjson.lib import readiness as RD
        from taxjson.lib import split_readings as SR
        ads = [{"kind": "split-reading", "symbol": "ZZQ.TO", "booked": {"aaa": 37.0},
                "other": {"bbb": 15.0}},
               {"kind": "split-reading", "symbol": "ZZR.TO", "booked": None, "other": None},
               {"kind": "pool-gap", "symbol": "ZZQ.TO"}]

        def kinds(accounts):
            got = RD.other_reading_advisories(Path("work"), accounts=accounts)
            return [(a["kind"], a["symbol"]) for a in got]
        every = [(a["kind"], a["symbol"]) for a in ads]
        with mock.patch.object(SR, "read_state", return_value={}), \
                mock.patch.object(SR, "advisories", return_value=ads):
            self.assertEqual(kinds(None), every)
            self.assertEqual(kinds(["bbb"]), every)
            self.assertEqual(kinds(["aaa", "ccc"]), every)
            self.assertEqual(kinds(["ccc"]), [("split-reading", "ZZR.TO"), ("pool-gap", "ZZQ.TO")])


if __name__ == "__main__":
    unittest.main()
