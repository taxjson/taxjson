"""scripts/nightly_mutation.py: what a night runs, and which survivors are new.

No mutant runs here: the reports are made up, on lines of the script's own neighbours.
"""
import contextlib
import importlib
import io
import json
import os
import sys
import unittest
from pathlib import Path

import _paths
from _tmpfiles import private_tmpfile

REPO = Path(_paths.REPO)


def _script(name):
    """A module of scripts/, which finds its neighbours there as when it is run."""
    folder = str(REPO / "scripts")
    sys.path.insert(0, folder)
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(folder)


nightly = _script("nightly_mutation")

REL = "src/taxjson/engine/ca/walk.py"


def _line_of(text):
    """The number of a line of REL that holds `text`."""
    for n, line in enumerate((REPO / REL).read_text(encoding="utf-8").splitlines(), 1):
        if text in line:
            return n
    raise AssertionError(f"{REL} has no line with {text!r}")


class TestNightlyMutation(unittest.TestCase):
    def setUp(self):
        self.line = _line_of("def _walk_rows")
        self.report = f"killed: 5\nSURVIVED: 1\n  {REL}:{self.line} [cmp]\n"

    def _state(self):
        """A path with no file yet, in a folder of its own."""
        with private_tmpfile("w", suffix=".json", delete=False) as f:
            pass
        os.remove(f.name)
        return Path(f.name)

    def _compare(self, report, state, day=0):
        with private_tmpfile("w", suffix=".txt", delete=False) as f:
            f.write(report)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nightly.main(["--compare", f.name, "--state", str(state), "--day", str(day)])
        return code, out.getvalue() + err.getvalue()

    def test_a_week_runs_every_engine_part_and_one_importer(self):
        week = [nightly.plan(d)[1] for d in range(nightly.PARTS + 1)]
        self.assertEqual([a[1] for a in week[:-1]],
                         [f"{k}/{nightly.PARTS}" for k in range(1, nightly.PARTS + 1)])
        self.assertEqual(week[-1][0], "--parser")

    def test_every_importer_has_its_turn_and_then_a_new_sample(self):
        self.assertEqual(set(nightly.PARSERS), set(_script("mutation_audit").PARSER_TARGETS))
        nights = [nightly.plan(w * 7 + nightly.PARTS) for w in range(2 * len(nightly.PARSERS))]
        self.assertEqual({a[1] for _, a in nights[:len(nightly.PARSERS)]}, set(nightly.PARSERS))
        self.assertEqual(len({name for name, _ in nights}), len(nights))

    def test_the_first_night_is_the_baseline_then_only_a_new_survivor_is_red(self):
        state = self._state()
        code, said = self._compare(self.report, state)
        self.assertEqual(code, 0, said)
        self.assertIn("the baseline for this part", said)
        self.assertEqual(self._compare(self.report, state)[0], 0)
        other = _line_of("def _walk_trade")
        code, said = self._compare(self.report + f"  {REL}:{other} [cmp]\n", state)
        self.assertEqual(code, 1, said)
        self.assertIn(f"{REL}:{other}", said)
        self.assertNotIn(f"{REL}:{self.line}`", said)
        self.assertEqual(len(json.loads(state.read_text(encoding="utf-8"))["known"]), 2)

    def test_an_unfinished_run_is_no_pass_and_leaves_the_state(self):
        state = self._state()
        code, said = self._compare("mutation run started\nprogress: 25 mutants\n", state)
        self.assertEqual(code, 2, said)
        self.assertFalse(state.exists())

    def test_it_runs_nothing_without_yes(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            nightly.main([])
        self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
