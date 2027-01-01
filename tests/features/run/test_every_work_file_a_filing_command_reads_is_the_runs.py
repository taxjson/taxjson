"""Every file of work/ a filing command reads is compared with the last run's
record of it, not the gains files alone (backlog TJ-6075).

A crypto account's base book put back from an earlier run was read as this
run's: `tjs t1135` gave a maximum cost of 100.00 for coins bought at 200.00,
exit 0, the books said clean, and `tjs carryover`, `tjs form-export` and
`tjs list` read it too. A native book, a registered account's gains and the
captured warnings (which say what the books miss) were read so as well.
Synthetic data only: made-up tickers, amounts under 1,000."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from taxjson.lib.checklist import gains_problems
from taxjson.lib.project_layout import read_toml
from _style import CapturedWidth
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project

_WIDTH = CapturedWidth()
_OPENED = {"to": None}      # an audit hook stays: it notes a file only while this is a set


def _note(event, args):
    if event == "open" and _OPENED["to"] is not None and isinstance(args[0], (str, os.PathLike)):
        _OPENED["to"].add(os.path.realpath(os.fspath(args[0])))


def setUpModule():
    _WIDTH.start()
    sys.addaudithook(_note)


def tearDownModule():
    _WIDTH.stop()


COIN = ("BUYSELL 2025-01-07 10:00:00 ZZC 10 CAD {p} {n} 0\n"
        "BUYSELL 2025-04-07 10:00:00 ZZC -4 CAD 25 100 0\n")
STOCK = ("BUYSELL 2025-01-07 10:00:00 ZXQ.TO 10 CAD 10 100 0\n"
         "BUYSELL 2025-04-07 10:00:00 ZXQ.TO -4 CAD 25 100 0\n"
         "ADJUST 2025-06-30 00:00:00 ZYQ.TO CAD -3 type=roc\n")
RRSP = ("BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 50 0\n"
        "BUYSELL 2025-05-05 10:00:00 ZZR.TO -5 CAD 12 60 0\n")
SETTINGS = 'local_timezone = "America/Toronto"\nprovince = "ON"'
FILING = ("sum", "estimate", "form-export", "gains-base", "gains-cra", "carryover", "t1135")


class _Project(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def project(self, files, crypto=(), **accounts):
        root = accounts_files_project(self.tmp / "p", accounts=accounts, files=files,
                                      settings=SETTINGS)
        toml = root / "taxjson.toml"
        text = toml.read_text()
        for name in crypto:
            table = f'[accounts.{name}]\ntype = "taxable"\n'
            text = text.replace(table, table + "crypto = true\n")
        toml.write_text(text)
        self.run_ok(root)
        return root

    def run_ok(self, root):
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])

    def problems(self, root):
        return [(p.kind, str(p)) for p in gains_problems(root, read_toml(root / "taxjson.toml")).problems]


class TestACryptoAccountsBaseBook(_Project):
    """Its own engine pass is its whole check: no wash file's record names
    the base book."""

    def _put_back(self):
        root = self.project({"coins/c.tt": COIN.format(p=10, n=100)}, ("coins",), coins="taxable")
        base = root / "work" / "coins_base.json"
        old = base.read_bytes()
        (root / "inputs/coins/c.tt").write_text(COIN.format(p=20, n=200))
        self.run_ok(root)
        self.assertEqual(self._t1135(root), 200.0)
        base.write_bytes(old)
        return root

    def _t1135(self, root):
        code, out, err = inproc(root, "t1135", "--json")
        self.assertEqual(code, 0, err[-1000:])
        return json.loads(out)["max_total_cost"]

    def test_put_back_from_an_earlier_run(self):
        root = self._put_back()
        said = ("work/coins_base.json is not as the last `tjs run` left it (replaced, restored or "
                "removed since)")
        for cmd in FILING:
            with self.subTest(cmd):
                code, out, err = inproc(root, cmd, "--json")
                self.assertEqual((code, out), (1, ""))
                self.assertIn(said, err)
                self.assertIn("tjs run", err)
        for force in ((), ("--force",)):
            code, _out, err = inproc(root, "close-year", "--yes", *force)
            self.assertEqual(code, 1)
            self.assertIn(said, err)
        code, out, _err = inproc(root, "list", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["books_state"]["problems"],
                         [{"kind": "files-replaced", "text": said}])
        code, out, _err = inproc(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "run-clean"]
        self.assertEqual([p["kind"] for p in step["problems"]], ["files-replaced"])
        # A run builds it again.
        self.run_ok(root)
        self.assertEqual(self._t1135(root), 200.0)
        self.assertEqual(self.problems(root), [])

    def test_removed(self):
        root = self._put_back()
        (root / "work" / "coins_base.json").unlink()
        self.assertEqual([k for k, _t in self.problems(root)], ["files-replaced"])

    def test_the_same_bytes_are_the_runs(self):
        root = self._put_back()
        self.run_ok(root)
        base = root / "work" / "coins_base.json"
        base.write_bytes(base.read_bytes())
        os.utime(base, (1, 1))
        self.assertEqual(self.problems(root), [])


class TestEveryFileRead(_Project):

    # Read, and judged elsewhere: the record of the inputs (its own problems),
    # and the report `tjs sum` leaves out when it is not the run's (TJ-6051).
    ELSEWHERE = {".inputs_fingerprint.json", "margin_report.json", "coins_report.json",
                 "rrsp_report.json"}

    def test_each_is_compared_with_the_runs_record(self):
        root = self.project({"margin/a.tt": STOCK, "coins/c.tt": COIN.format(p=10, n=100),
                             "rrsp/r.tt": RRSP}, ("coins",),
                            margin="taxable", coins="taxable", rrsp="sheltered")
        self.assertEqual(self.problems(root), [])
        work = Path(os.path.realpath(root / "work"))
        _OPENED["to"] = opened = set()
        try:
            for cmd in FILING:
                code, out, err = inproc(root, cmd, "--json")
                self.assertEqual(code, 0, cmd + err[-1000:])
        finally:
            _OPENED["to"] = None
        names = sorted(p.name for p in map(Path, opened) if p.parent == work and p.is_file())
        for some in ("margin_raw.json", "coins_base.json", "rrsp_gains.json", "margin_gains.json.diag"):
            self.assertIn(some, names)
        for name in names:
            if name in self.ELSEWHERE:
                continue
            with self.subTest(name):
                aside = self.tmp / "aside"
                (work / name).rename(aside)
                try:
                    said = self.problems(root)
                finally:
                    aside.rename(work / name)
                self.assertEqual(len(said), 1, said)        # one fact, said once
        self.assertEqual(self.problems(root), [])

    def test_the_warning_of_a_missing_purchase_removed(self):
        # `tjs form-export` reads it: with it gone the books read ready.
        root = self.project({"margin/a.tt": STOCK}, margin="taxable")
        ready = json.loads(inproc(root, "form-export", "--json")[1])["readiness"]["complete"]
        self.assertFalse(ready)
        for f in (root / "work").glob("margin_*.diag"):
            f.unlink()
        code, _out, err = inproc(root, "form-export", "--json")
        self.assertEqual(code, 1)
        self.assertIn("work/margin_gains.json.diag", err)
        self.assertIn("are not as the last `tjs run` left them", err)

    def test_a_warning_the_next_run_does_not_make(self):
        root = self.project({"margin/a.tt": STOCK}, margin="taxable")
        (root / "inputs/margin/a.tt").write_text(STOCK.split("ADJUST")[0])
        self.run_ok(root)
        self.assertFalse((root / "work" / "margin_gains.json.diag").exists())
        self.assertEqual(self.problems(root), [])


if __name__ == "__main__":
    unittest.main()
