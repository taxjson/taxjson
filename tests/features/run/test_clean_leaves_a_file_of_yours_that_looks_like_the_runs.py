"""`tjs clean` takes a file of yours that only looks like one of the run's
for what it is (backlog TJ-6187, TJ-6242, TJ-6189).

- A file in work/.deps/ in a record's outline, its fields not as their
  writer writes them, or a run's list whose entries are none: refused,
  named. The records and the list a real run writes, each kind: accepted.
- work/compare/.partial-run that is not the accounts `tjs run --account`
  rebuilt: refused; the run's own: removed.
- A file saved at a planned name once the clean has read it: left, named.

All data synthetic."""
import json
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_clean_files import plant
from _support.cli_command_runs import _tjs
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project
from _tmpfiles import private_dir

from taxjson.lib import clean as CL
from taxjson.lib import records as R

_BOOK = ("BUYSELL 2025-01-08 10:00:00 {t} 100 CAD 5 -500 0\n"
         "BUYSELL 2025-03-04 10:00:00 {t} -40 CAD 6 240 0\n")


class TestWhatCleanTakesForTheRuns(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = accounts_files_project(
            Path(private_dir()) / "p", accounts={"margin": "taxable", "tfsa": "sheltered"},
            files={"margin/t.tt": _BOOK.format(t="ZYQ.TO"), "tfsa/t.tt": _BOOK.format(t="ZXQ.TO")})
        for args in (("run", "--no-input"), ("winners", "all"),
                     ("run", "--no-input", "--account", "margin")):
            r = _tjs(cls.root, *args)
            if r.returncode:
                raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])

    def _refuses(self, rel: str) -> None:
        r = _tjs(self.root, "clean", "--json")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn(rel, r.stderr)
        self.assertTrue((self.root / rel).is_file())

    def test_a_record_in_outline_only(self):
        ok = {"size": 1, "mtime_ns": 2, "sha256": "0" * 64}
        for doc in ({"format": 2, "loss_check": "my notes"}, {"format": 2, "wash": "laundry"},
                    {"format": 2, "loss_check": None}, {"format": 2, "wash": {"blend": "x"}},
                    {"format": 2, "loss_check": {"check": "pass", "of": {"my": "file"}}},
                    {"format": 2, "wash": {"blend": "x", "wash": ok, "inputs": {"a": "b"},
                                           "books": []}}):
            with self.subTest(doc=doc):
                p = plant(self.root / "work/.deps/notes.json", json.dumps(doc))
                self.addCleanup(p.unlink, missing_ok=True)
                self._refuses("work/.deps/notes.json")

    def test_a_list_of_no_runs(self):
        p = self.root / "work/.deps/run.json"
        real = p.read_text()
        self.addCleanup(p.write_text, real)
        good = json.loads(real)
        self.assertTrue(R.run_list_shape(good))
        for doc in ({"format": 2, "instances": {"my note": {"foo": 1}}},
                    {"format": 2, "instances": {"work/a.json": {"row": "base", "foo": "1"}}},
                    {"format": 2, "instances": {"work/a.json": {"account": "a"}}},
                    {**good, "loss_checks": {"mine": 1}}, {**good, "noted": "yes"}):
            with self.subTest(doc=sorted(doc)):
                p.write_text(json.dumps(doc))
                self._refuses("work/.deps/run.json")

    def test_every_record_a_run_wrote_is_one(self):
        recs = [rp for rp in (self.root / "work/.deps").rglob("*.json") if rp.name != R.RUN_FILE]
        fields = {f for rp in recs for f in json.loads(rp.read_text())}
        self.assertLessEqual({"out", "pending", "wash", "loss_check"}, fields)
        for rp in recs:
            self.assertEqual(R.read_strict(rp)[0], R.OK, rp.name)

    def test_the_mark_of_an_account_run(self):
        p = self.root / "work/compare/.partial-run"
        real = p.read_text()
        self.addCleanup(p.write_text, real)
        self.assertEqual(real, "margin\n")
        self.assertEqual(_tjs(self.root, "clean", "--dry-run", "--json").returncode, 0)
        for text in ("mine\n", "", "tfsa\nmargin\n", "margin\nmy note\n"):
            with self.subTest(text=text):
                p.write_text(text)
                self._refuses("work/compare/.partial-run")

    def test_a_file_saved_once_the_clean_has_read_it(self):
        import shutil
        root = Path(private_dir()) / "p"
        shutil.copytree(self.root, root)
        real = CL.remove

        def saved(pl):
            for n in ("reports/fees.rpt", "work/margin_base.json"):
                (root / n).write_text("mine\n")
            real(pl)
        with mock.patch.object(CL, "remove", saved):
            code, out, err = inproc(root, "clean", "--json")
        self.assertEqual(code, 0, err)
        for n in ("reports/fees.rpt", "work/margin_base.json"):
            self.assertEqual((root / n).read_text(), "mine\n")
            self.assertIn(n, json.loads(out)["not_written"])
        self.assertFalse((root / "reports/margin.sum").exists())


if __name__ == "__main__":
    unittest.main()
