"""scripts/nightly_mutation.py: what a night runs, and which survivors are new.

No mutant runs here: the reports are made up, on lines of the script's own neighbours.
"""
import contextlib
import importlib
import io
import json
import os
import re
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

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

    def _compare(self, report, state, day=0, first=False):
        """`--compare` against the list at `state`; `first`: start that list."""
        with private_tmpfile("w", suffix=".txt", delete=False) as f:
            f.write(report)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nightly.main(["--compare", f.name, "--state", str(state), "--day", str(day),
                                 *(["--first"] if first else [])])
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
        code, said = self._compare(self.report, state, first=True)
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
        code, said = self._compare("mutation run started\nprogress: 25 mutants\n", state, first=True)
        self.assertEqual(code, 2, said)
        self.assertFalse(state.exists())

    def test_the_write_up_says_which_list_it_was_judged_against(self):
        """TJ-6616."""
        state = self._state()
        with mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "77"}):
            said = self._compare(self.report, state, first=True)[1]
        self.assertIn("There was no earlier list to load: nothing here could be new.", said)
        self.assertNotIn("Loaded", said)
        with mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "78"}):
            said = self._compare(self.report, state, day=nightly.PARTS)[1]
        self.assertIn("Loaded the list of earlier nights, saved by run 77: 1 survivors known, "
                      "from engine 1/6.", said)
        said = self._compare(self.report, state)[1]
        self.assertIn("saved by run 78: 1 survivors known, from engine 1/6, 1 importer sample.", said)

    def test_a_list_an_older_script_wrote_is_read(self):
        state = self._state()
        state.write_text(json.dumps({"parts": ["engine 1/6"], "known": []}), encoding="utf-8")
        code, said = self._compare(self.report, state)
        self.assertEqual(code, 1, said)
        self.assertIn("Loaded the list of earlier nights: 0 survivors known, from engine 1/6.", said)

    def _refused(self, state, *more):
        """What a run with `more` says that stops before it plants anything."""
        with private_tmpfile("w", suffix=".md", delete=False) as f:
            pass
        err = io.StringIO()
        with mock.patch.object(nightly.subprocess, "run", side_effect=AssertionError("it ran")), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = nightly.main(["--yes", "--state", str(state), "--report", f.name, *more])
        self.assertEqual(code, 2)
        summary = Path(f.name).read_text(encoding="utf-8")
        said = err.getvalue().removeprefix("Error: ").strip()
        self.assertIn(f"Not run: {said}", summary)       # the run's page says it too
        return said

    def test_a_night_that_finds_no_list_fails_and_says_so(self):
        """TJ-6616: with no list a night was green whatever it found."""
        state = self._state()
        said = self._refused(state)
        self.assertIn("there is no list of known survivors from an earlier night", said)
        self.assertIn("run it with --first", said)
        self.assertFalse(state.exists())
        self.assertEqual(self._compare(self.report, state)[0], 2)

    def test_a_damaged_list_fails_too_and_first_starts_a_new_one(self):
        state = self._state()
        for damaged in ('{"parts": ["engine 1/6"', "[]", '{"parts": []}'):
            state.write_text(damaged, encoding="utf-8")
            self.assertIn("the list of known survivors cannot be read", self._refused(state))
            self.assertEqual(state.read_text(encoding="utf-8"), damaged)
        self.assertEqual(self._compare(self.report, state, first=True)[0], 0)
        self.assertEqual(self._compare(self.report, state)[0], 0)

    def test_first_does_not_throw_a_good_list_away(self):
        state = self._state()
        self._compare(self.report, state, first=True)
        kept = state.read_text(encoding="utf-8")
        self.assertIn("there is a list of known survivors already", self._refused(state, "--first"))
        self.assertEqual(state.read_text(encoding="utf-8"), kept)

    def test_it_runs_nothing_without_yes(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            nightly.main([])
        self.assertEqual(stop.exception.code, 2)


class TestTheListIsKeptBetweenRuns(unittest.TestCase):
    """nightly-mutation.yml: the runner's home is wiped after each job (TJ-6616)."""

    WF = REPO / ".github" / "workflows" / "nightly-mutation.yml"

    def setUp(self):
        self.text = self.WF.read_text(encoding="utf-8")
        self.steps = re.split(r"(?m)^      - ", self.text.partition("    steps:\n")[2])[1:]

    def _step(self, what):
        """(the place, the text) of the one step that holds `what`."""
        found = [(n, s) for n, s in enumerate(self.steps) if what in s]
        self.assertEqual(len(found), 1, what)
        return found[0]

    def test_restored_before_the_check_and_saved_after_it_though_it_failed(self):
        restore, got = self._step("actions/cache/restore@")
        check, run = self._step("scripts/nightly_mutation.py --yes")
        look, looks = self._step("id: known")
        save, kept = self._step("actions/cache/save@")
        self.assertLess(restore, check)
        self.assertLess(check, look)
        self.assertLess(look, save)
        for step in (looks, kept):          # (a night that finds something new exits 1)
            self.assertIn("if: always()", step)
        self.assertIn("steps.known.outputs.there == 'yes'", kept)
        # One file for all: what the check writes is what is looked for, saved and restored.
        place = re.search(r"path: ~/(\S+)", got).group(1)
        self.assertIn(f"path: ~/{place}\n", kept)
        self.assertIn(f'--state "$HOME/{place}"', run)
        self.assertIn(f'[ -f "$HOME/{place}" ]', looks)

    def test_the_key_ends_in_the_run_and_attempt_and_is_restored_by_its_prefix(self):
        got, kept = (self._step(f"actions/cache/{what}@")[1] for what in ("restore", "save"))
        prefix = re.search(r"restore-keys: (\S+)", got).group(1)
        for step in (got, kept):
            self.assertIn(f"key: {prefix}${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}\n", step)
            self.assertRegex(step, r"actions/cache/\w+@[0-9a-f]{40}  # v\d")

    def test_only_a_run_by_hand_that_says_so_starts_a_list(self):
        run = self._step("scripts/nightly_mutation.py --yes")[1]
        self.assertIn("FIRST: ${{ inputs.first && '--first' || '' }}\n", run)
        self.assertIn("--yes $FIRST ", run)
        self.assertRegex(self.text, r"\n  workflow_dispatch:\n    inputs:\n      first:\n"
                                    r"(?:        .*\n)*        type: boolean\n        default: false\n")

    def test_house_toml_names_this_workflow(self):
        toml = tomllib.loads((REPO / "house.toml").read_text(encoding="utf-8"))
        self.assertEqual(toml["nightly"], {"mutation": self.WF.name})


if __name__ == "__main__":
    unittest.main()
