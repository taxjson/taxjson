"""`tjs run` exports only the reports/ files its stages wrote, as they wrote
them, and replaces or removes an earlier copy in the exports folder only
while it holds the bytes the earlier export recorded (backlog TJ-6193,
pipeline/run `_write_exports`, `_drop_exports`).

- A file of yours in reports/ under a name the export takes
  (`*_holdings.toml`): not copied; nor one whose record holds its bytes
  that no stage of this run wrote.
- The export's record holds each copy's hash.
- An earlier copy edited since: kept as it is, named in one warning, this
  run's copy of it not written; the others written as before.
- An earlier copy this run no longer writes (the account renamed): removed
  as written, kept and named when edited.
- An export that fails part-way removes only the copies as the earlier or
  this export wrote them.
- A run stopped between two copies: Ctrl-C leaves none of the export (the
  earlier run's included); a stop no handler sees (the process killed)
  leaves copies the record written before the first copy names with their
  hashes, so the next run replaces them and `tjs clean` removes them.
- An older taxjson's export (its record holds no hashes): the first run
  moves its copies to work/kept/, says so once, and writes its own.

All data synthetic."""
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from _support.cli_clean_files import plant, written
from _support.cli_command_runs import REPO, _tjs
from _support.years_multi_projects import multi
from _tmpfiles import private_dir

from taxjson.pipeline import run as RUN

def _project() -> Path:
    """The 2025 folder of a project of year folders sharing their inputs
    (../inputs/), its export in ../exports/."""
    return multi("canada", years=(2025,)) / "2025"


def _run(test: unittest.TestCase, root: Path) -> str:
    r = _tjs(root, "run", "--no-input")
    test.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
    return " ".join((r.stdout + r.stderr).split())


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestWhatIsCopied(unittest.TestCase):

    def test_a_file_of_yours_in_reports_is_not_copied(self):
        root = _project()
        _run(self, root)
        plant(root / "reports/zzbroker_holdings.toml", "[positions]\n")
        _run(self, root)
        self.assertTrue((root.parent / "exports/margin_holdings.toml").is_file())
        self.assertFalse((root.parent / "exports/zzbroker_holdings.toml").exists())

    def test_a_report_no_stage_of_this_run_wrote_is_not_copied(self):
        """A report under a name the export takes whose record holds its
        bytes, but that no stage of this run wrote (an earlier run's, or
        one put back with its record): not copied."""
        root = _project()
        _run(self, root)
        written(root / "reports/zzbroker_holdings.toml", "[positions]\n")
        _run(self, root)
        self.assertTrue((root.parent / "exports/margin_holdings.toml").is_file())
        self.assertFalse((root.parent / "exports/zzbroker_holdings.toml").exists())

    def test_the_record_holds_each_copys_hash(self):
        root = _project()
        _run(self, root)
        doc = json.loads((root.parent / "exports/.taxjson-exports.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(doc["sha256"]), doc["files"])
        self.assertIn("margin_holdings.toml", doc["files"])
        for name, digest in doc["sha256"].items():
            self.assertEqual(_sha(root.parent / "exports" / name), digest, name)


class TestAnEarlierCopy(unittest.TestCase):

    def test_edited_since_is_kept_and_named(self):
        root = _project()
        _run(self, root)
        mine = root.parent / "exports/margin_holdings.toml"
        mine.write_text(mine.read_text(encoding="utf-8") + "# my note\n", encoding="utf-8")
        edited = mine.read_bytes()
        said = _run(self, root)
        self.assertEqual(mine.read_bytes(), edited)
        self.assertIn("kept 1 file(s) in ../exports/ that no export of taxjson's wrote as "
                      "they are: ../exports/margin_holdings.toml", said)
        doc = json.loads((root.parent / "exports/.taxjson-exports.json").read_text(encoding="utf-8"))
        self.assertNotIn("margin_holdings.toml", doc["files"])
        self.assertIn("wash_radar_margin.rpt", doc["files"])

    def test_no_longer_written_goes_as_written_and_stays_edited(self):
        for edit in (False, True):
            with self.subTest(edit=edit):
                root = _project()
                _run(self, root)
                old = root.parent / "exports/wash_radar_margin.rpt"
                if edit:
                    old.write_text("my radar notes\n", encoding="utf-8")
                cfg = root / "taxjson.toml"
                cfg.write_text(cfg.read_text(encoding="utf-8").replace(
                    "[accounts.margin]", "[accounts.second]"), encoding="utf-8")
                (root.parent / "inputs/margin").rename(root.parent / "inputs/second")
                said = _run(self, root)
                self.assertTrue((root.parent / "exports/wash_radar_second.rpt").is_file())
                self.assertEqual(old.exists(), edit)
                if edit:
                    self.assertEqual(old.read_text(encoding="utf-8"), "my radar notes\n")
                    self.assertIn("../exports/wash_radar_margin.rpt", said)


class TestAFailedExport(unittest.TestCase):

    def test_only_copies_as_written_go(self):
        dst = Path(private_dir()) / "exports"
        ours = plant(dst / "a_holdings.toml", "[positions]\n")
        edited = plant(dst / "b_holdings.toml", "[positions] # my note\n")
        new = plant(dst / "c_holdings.toml", "[positions]\n")
        plant(dst / ".taxjson-exports.json", json.dumps(
            {"schema_version": 1, "year": 2025, "files": ["a_holdings.toml", "b_holdings.toml"],
             "sha256": {"a_holdings.toml": _sha(ours),
                        "b_holdings.toml": hashlib.sha256(b"[positions]\n").hexdigest()}}))
        stuck = RUN._drop_exports(dst, {"c_holdings.toml": _sha(new)},
                                  {"a_holdings.toml": (_sha(ours),),
                                   "b_holdings.toml": (hashlib.sha256(b"[positions]\n").hexdigest(),)})
        self.assertEqual(stuck, [])
        self.assertFalse(ours.exists())
        self.assertFalse(new.exists())
        self.assertEqual(edited.read_text(encoding="utf-8"), "[positions] # my note\n")
        self.assertFalse((dst / ".taxjson-exports.json").exists())


# `tjs run` with its export stopped as it is about to write its Nth copy:
# KeyboardInterrupt (what a Ctrl-C there raises), or the process ended
# with no handler run (`kill`).
_STOPPED = ("import os, runpy, sys\n"
            "from pathlib import Path\n"
            "from taxjson.lib import safe_write\n"
            "how, n = sys.argv.pop(1), int(sys.argv.pop(1))\n"
            "real, seen = safe_write.write_changed, [0]\n"
            "def _stop(final, data, **kw):\n"
            "    p = Path(final)\n"
            "    if p.parent.name == 'exports' and not p.name.startswith('.'):\n"
            "        seen[0] += 1\n"
            "        if seen[0] == n and how == 'kill':\n"
            "            os._exit(137)\n"
            "        if seen[0] == n:\n"
            "            raise KeyboardInterrupt\n"
            "    return real(final, data, **kw)\n"
            "safe_write.write_changed = _stop\n"
            "runpy.run_module('taxjson.bin.taxjson_run', run_name='__main__',"
            " alter_sys=True)\n")


def _record(root: Path) -> dict:
    return json.loads((root.parent / "exports/.taxjson-exports.json").read_text(encoding="utf-8"))


class TestAStoppedExport(unittest.TestCase):

    def _stopped(self, root: Path, how: str, n: int) -> int:
        env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                   PYTHONPATH=os.pathsep.join(filter(None, (
                       str(REPO / "src"), os.environ.get("PYTHONPATH")))))
        r = subprocess.run([sys.executable, "-P", "-c", _STOPPED, how, str(n), "-C",
                            str(root), "run", "--no-input"], env=env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=600)
        return r.returncode

    def _one_run(self, root: Path, first: dict) -> None:
        """The folder holds one run's export: every copy the first run
        wrote, as the record says, and nothing kept."""
        said = _run(self, root)
        self.assertNotIn("kept", said)
        doc = _record(root)
        self.assertEqual(doc["files"], first["files"])
        self.assertNotIn("pending", doc)
        self.assertEqual(sorted(p.name for p in (root.parent / "exports").iterdir()),
                         sorted([*doc["files"], ".taxjson-exports.json"]))
        for name, digest in doc["sha256"].items():
            self.assertEqual(_sha(root.parent / "exports" / name), digest, name)

    def test_ctrl_c_between_two_copies_leaves_none(self):
        root = _project()
        _run(self, root)
        first = _record(root)
        self.assertEqual(self._stopped(root, "stop", 3), 130)
        self.assertEqual(sorted(p.name for p in (root.parent / "exports").iterdir()), [])
        self._one_run(root, first)

    def test_killed_between_two_copies_its_copies_are_known(self):
        root = _project()
        _run(self, root)
        first = _record(root)
        self.assertEqual(self._stopped(root, "kill", 3), 137)
        doc = _record(root)
        self.assertEqual(sorted(doc["pending"]), first["files"])
        for p in (root.parent / "exports").iterdir():
            if p.name != ".taxjson-exports.json":
                self.assertIn(_sha(p), (doc["sha256"].get(p.name), doc["pending"][p.name]),
                              p.name)
        self._one_run(root, first)

    def test_killed_then_tjs_clean_removes_it(self):
        root = _project()
        _run(self, root)
        self.assertEqual(self._stopped(root, "kill", 3), 137)
        _run(self, root)
        self.assertEqual(self._stopped(root, "kill", 2), 137)
        self.assertIn("pending", _record(root))
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root.parent / "exports").exists())


# `tjs run` with the exports folder as if on another file system: a rename
# from it to anywhere else fails as the kernel's does (EXDEV).
_EXDEV = ("import errno, os, runpy, sys\n"
          "real = os.rename\n"
          "def _rename(src, dst, *a, **kw):\n"
          "    s, d = os.path.abspath(os.fspath(src)), os.path.abspath(os.fspath(dst))\n"
          "    if ('/exports/' in s) != ('/exports/' in d):\n"
          "        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), os.fspath(src))\n"
          "    return real(src, dst, *a, **kw)\n"
          "os.rename = _rename\n"
          "runpy.run_module('taxjson.bin.taxjson_run', run_name='__main__',"
          " alter_sys=True)\n")


class TestAnOlderTaxjsonsExport(unittest.TestCase):
    """Its record lists the copies and holds no hash of any (an older
    taxjson's): the first run moves to work/kept/ each that does not hold
    the bytes this run writes there, says so in one line (the list behind
    `--details`), and writes its own in their place: the folder holds one
    run's, nothing is lost (an edited copy included), wherever the folder
    is."""

    def _older(self, root: Path) -> dict:
        """The export after one run, its record made an older taxjson's and
        one copy edited; the copies' bytes."""
        _run(self, root)
        first = _record(root)
        exports = root.parent / "exports"
        (exports / ".taxjson-exports.json").write_text(json.dumps(
            {"schema_version": 1, "year": 2025, "files": first["files"]}), encoding="utf-8")
        mine = exports / "margin_holdings.toml"
        mine.write_text(mine.read_text(encoding="utf-8") + "# my note\n", encoding="utf-8")
        return {n: (exports / n).read_bytes() for n in first["files"]}

    def _one_run(self, root: Path, old: dict, said: str) -> list:
        """The folder holds this run's copies, as its record says; work/kept/
        the older copies that did not hold this run's bytes (the edited one,
        those that carry the time they were made), the others left where
        they were (the README, the radar's report). Those moved."""
        exports = root.parent / "exports"
        self.assertNotIn("could not be moved", said)
        self.assertNotIn("kept 1 file(s)", said)
        self.assertNotIn("no export of taxjson's wrote", said)
        doc = _record(root)
        self.assertEqual(doc["files"], sorted(old))
        for name, digest in doc["sha256"].items():
            self.assertEqual(_sha(exports / name), digest, name)
        moved = sorted(n for n in old if (exports / n).read_bytes() != old[n])
        self.assertIn("margin_holdings.toml", moved)
        self.assertNotIn("README.txt", moved)
        self.assertNotIn("wash_radar_margin.rpt", moved)
        self.assertEqual(sorted(os.listdir(root / "work/kept")), moved)
        self.assertEqual({n: (root / "work/kept" / n).read_bytes() for n in moved},
                         {n: old[n] for n in moved})
        self.assertIn(f"moved {len(moved)} {'copy' if len(moved) == 1 else 'copies'} an "
                      f"older taxjson's export wrote in ../exports/ to work/kept/ (its "
                      f"record holds no hash, so an edit since cannot be told): "
                      f"{', '.join(f'../exports/{n}' for n in moved[:3])}"
                      f"{f' +{len(moved) - 3} more' if len(moved) > 3 else ''}; this "
                      f"run's are written in their place", said)
        later = _run(self, root)
        self.assertNotIn("moved", later)
        self.assertNotIn("kept", later)
        return moved

    def test_moved_aside_then_this_runs_written(self):
        root = _project()
        old = self._older(root)
        said = _run(self, root)
        self.assertNotIn(" -> work/kept/", said)        # (the list: --details)
        self._one_run(root, old, said)

    def test_from_another_file_system(self):
        root = _project()
        old = self._older(root)
        env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                   PYTHONPATH=os.pathsep.join(filter(None, (
                       str(REPO / "src"), os.environ.get("PYTHONPATH")))))
        r = subprocess.run([sys.executable, "-P", "-c", _EXDEV, "-C", str(root), "run",
                            "--no-input", "--details"], env=env, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=600)
        said = " ".join((r.stdout + r.stderr).split())
        self.assertEqual(r.returncode, 0, said[-3000:])
        for n in self._one_run(root, old, said):
            self.assertIn(f"../exports/{n} -> work/kept/{n}", said)


if __name__ == "__main__":
    unittest.main()
