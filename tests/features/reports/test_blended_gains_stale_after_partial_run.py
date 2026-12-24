"""Stale blended gains after another account's partial run (GitHub #15).

A blended result (`<acct>_gains_wash.json`, written by the cross-account
pass of a full `tjs run`) depends on EVERY taxable account in the
blend: Canada pools the cost of identical property across accounts
(s.47) and a buy in one account can make a loss in another superficial;
the US matches wash sales across accounts. `run --account B` rebuilds
B's books but skips the blended pass, and the stale check looked only at
A's own base/gains and sheltered_base.json, so A's report served the old
blend silently. The blended pass now records its members and a
fingerprint of each input (in each wash file's record, work/.deps/:
TJ-1804; work/.wash_inputs.json before); a changed input of
any member makes every wash file of that blend stale (the same warning,
checklist attention and close-year stop as before). All data synthetic.

Formerly: test_fix_issues_blend_stale
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
import _paths

REPO_ROOT = _paths.REPO


def _put(p: Path, text: str, t: float) -> Path:
    p.write_text(text)
    os.utime(p, (t, t))
    return p


class TestStaleWashInputsUnit(unittest.TestCase):

    def test_issue_repro_without_a_record(self):
        # The issue's synthetic steps: a wash file with no record of its
        # blend (written by an older taxjson) and B rebuilt after it.
        from taxjson.lib.report_model import (resolve_gains_files,
                                              stale_wash_inputs)
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            for name in ("a_gains_wash.json", "a_base.json", "a_gains.json",
                         "b_base.json", "b_gains.json"):
                _put(work / name, "{}", 100)
            for name in ("b_base.json", "b_gains.json"):
                os.utime(work / name, (200, 200))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                result = resolve_gains_files(work, account="a")
            self.assertEqual(result["a"].name, "a_gains_wash.json")
            self.assertIn("b_base.json",
                          stale_wash_inputs(work / "a_gains_wash.json"))
            self.assertIn("a_gains_wash.json", err.getvalue())
            self.assertIn("b_base.json", err.getvalue())

    def test_without_a_record_intermediates_are_not_accounts(self):
        from taxjson.lib.report_model import stale_wash_inputs
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            for name in ("a_gains_wash.json", "a_gains.json",
                         "b_gains.json", "b_base.json"):
                _put(work / name, "{}", 100)
            # The account's own raw intermediates and the blended pass's
            # dot-prefixed files are not other accounts.
            for name in ("a_raw_base.json", "a_raw_gains.json",
                         "a_raw_base_gains.json", ".blend_base.json"):
                _put(work / name, "{}", 200)
            self.assertEqual(stale_wash_inputs(work / "a_gains_wash.json"),
                             [])

    def _blend(self, work: Path):
        from taxjson.lib.report_model import record_wash_inputs
        files = {n: _put(work / n, json.dumps({"n": n}), 100)
                 for n in ("a_base.json", "a_gains.json", "b_base.json",
                           "b_gains.json")}
        washes = [_put(work / f"{x}_gains_wash.json", "{}", 150)
                  for x in ("a", "b")]
        record_wash_inputs(work, washes, list(files.values()),
                           blend="blend")
        return files, washes

    def test_member_changed_after_the_blend(self):
        from taxjson.lib.report_model import stale_wash_inputs
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files, (wa, wb) = self._blend(work)
            self.assertEqual(stale_wash_inputs(wa), [])
            self.assertEqual(stale_wash_inputs(wb), [])
            # B rebuilt with different books (an --account B run).
            _put(files["b_base.json"], json.dumps({"n": "changed"}), 120)
            self.assertEqual(stale_wash_inputs(wa), ["b_base.json"])
            self.assertEqual(stale_wash_inputs(wb), ["b_base.json"])

    def test_member_removed_or_a_sheltered_book_appears(self):
        from taxjson.lib.report_model import (record_wash_inputs,
                                              stale_wash_inputs)
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files = {n: _put(work / n, "{}", 100)
                     for n in ("a_base.json", "b_base.json")}
            wa = _put(work / "a_gains_wash.json", "{}", 150)
            record_wash_inputs(work, [wa], list(files.values())
                               + [work / "sheltered_base.json"],
                               blend="blend")
            files["b_base.json"].unlink()
            _put(work / "sheltered_base.json", "{}", 120)
            self.assertEqual(stale_wash_inputs(wa),
                             ["b_base.json", "sheltered_base.json"])

    def test_identical_rebuild_is_not_stale(self):
        # Same content rewritten later (a --fast no-op, a re-run that
        # changed nothing): the fingerprint's hash still matches.
        from taxjson.lib.report_model import stale_wash_inputs
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files, (wa, _wb) = self._blend(work)
            text = files["b_base.json"].read_text()
            _put(files["b_base.json"], text, 120)
            self.assertEqual(stale_wash_inputs(wa), [])

    def test_own_inputs_rebuilt_unchanged_are_current(self):
        # A no-op `run --account a`: a's own base and gains rewritten
        # later with the same bytes — current by the record's hash (it
        # used to warn by their mtime); changed bytes are still stale.
        from taxjson.lib.report_model import stale_wash_inputs
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files, (wa, _wb) = self._blend(work)
            for n in ("a_base.json", "a_gains.json"):
                _put(files[n], files[n].read_text(), 400)
            self.assertEqual(stale_wash_inputs(wa), [])
            _put(files["a_gains.json"], json.dumps({"n": "x"}), 500)
            self.assertEqual(stale_wash_inputs(wa), ["a_gains.json"])

    def test_own_inputs_without_a_record_go_by_mtime(self):
        from taxjson.lib.report_model import stale_wash_inputs
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            wa = _put(work / "a_gains_wash.json", "{}", 150)
            _put(work / "a_gains.json", "{}", 400)
            _put(work / "a_base.json", "{}", 100)
            self.assertEqual(stale_wash_inputs(wa), ["a_gains.json"])

    def test_a_wash_file_rewritten_outside_the_blend_is_stale(self):
        # The record describes the wash file it fingerprinted; a wash file
        # that is not it (copied over, restored from a backup) is stale
        # itself, newer than every input or not: it fell back to the
        # record-less check, which a newer copy always passed (TJ-6000).
        from taxjson.lib.report_model import (WASH_REPLACED, resolve_gains_files,
                                              stale_wash_inputs, stale_wash_text,
                                              wash_replaced)
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files, (wa, wb) = self._blend(work)
            _put(files["b_base.json"], json.dumps({"n": "x"}), 120)
            _put(wa, '{"other": 1}', 300)
            self.assertTrue(wash_replaced(wa))
            self.assertFalse(wash_replaced(wb))
            self.assertEqual(stale_wash_inputs(wa), ["a_gains_wash.json"])
            self.assertEqual(stale_wash_text(wa), f"a_gains_wash.json {WASH_REPLACED}")
            self.assertEqual(stale_wash_text(wb), "older than b_base.json")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                resolve_gains_files(work, account="a")
            self.assertIn(f"warning: a_gains_wash.json {WASH_REPLACED} — wash-adjusted "
                          f"numbers are stale", err.getvalue())

    def test_the_same_bytes_or_no_record_are_not_a_replaced_file(self):
        # Rewritten with the same bytes (a run that changed nothing): its
        # record's hash still matches. With no record (an older taxjson's
        # file) the file times judge it, as before.
        from taxjson.lib.report_model import stale_wash_inputs, wash_replaced
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            _files, (wa, _wb) = self._blend(work)
            _put(wa, wa.read_text(), 300)
            self.assertFalse(wash_replaced(wa))
            self.assertEqual(stale_wash_inputs(wa), [])
            bare = _put(work / "c_gains_wash.json", "{}", 300)
            _put(work / "c_gains.json", "{}", 100)
            self.assertFalse(wash_replaced(bare))
            self.assertEqual(stale_wash_inputs(bare), [])
            bare.unlink()
            self.assertFalse(wash_replaced(bare))

    def test_a_copy_of_the_same_size_given_the_recorded_time_is_replaced(self):
        # Size and time are no proof here: only the hash (TJ-6000).
        from _support.engine_wash_records import rerecord_wash_files
        from taxjson.lib.records import read_record
        from taxjson.lib.report_model import stale_wash_inputs, wash_replaced
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            _files, (wa, _wb) = self._blend(work)
            wa.write_text('{"n": 1}')
            rerecord_wash_files(work)
            self.assertFalse(wash_replaced(wa))
            rec = read_record(wa)["wash"]["wash"]
            wa.write_text('{"n": 2}')
            self.assertEqual(wa.stat().st_size, rec["size"])
            os.utime(wa, ns=(rec["mtime_ns"], rec["mtime_ns"]))
            self.assertTrue(wash_replaced(wa))
            self.assertEqual(stale_wash_inputs(wa), ["a_gains_wash.json"])

    def test_a_damaged_wash_file_is_left_to_its_readers(self):
        # Not JSON, or JSON that is no object: no replaced file, so the
        # readers' own errors name the damage (TJ-0641), not TJ-6000's.
        from taxjson.lib.report_model import wash_replaced
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            _files, (wa, _wb) = self._blend(work)
            for text in ("{not json", "[]", "", "\xff\xfe"):
                with self.subTest(text=text):
                    wa.write_text(text, encoding="latin-1")
                    self.assertFalse(wash_replaced(wa))
            wa.write_text('{"other": 1}')
            self.assertTrue(wash_replaced(wa))

    def test_the_checklist_says_which(self):
        from types import SimpleNamespace
        from taxjson.lib.checklist import _stale_wash_words
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            files, (wa, _wb) = self._blend(work)
            _put(files["b_base.json"], json.dumps({"n": "x"}), 120)
            _put(wa, '{"other": 1}', 300)
            self.assertEqual(
                _stale_wash_words(SimpleNamespace(cache=work), ["a", "b"]),
                "the wash-adjusted books of a are not the files the last wash pass "
                "wrote (copied over or restored since); the wash-adjusted books of b "
                "are older than their inputs (a `run --account` skipped the "
                "cross-account pass) — run `tjs run`")

    def test_record_is_each_wash_file_s_and_owner_only(self):
        # In the wash file's record (lib/records, under work/.deps/), no
        # file of its own (TJ-1804): the pass's blend for each.
        from taxjson.lib.records import read_record, record_path
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            _files, washes = self._blend(work)
            for w in washes:
                p = record_path(w)
                self.assertEqual(p.parent.name, ".deps")
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
                self.assertEqual(read_record(w)["wash"]["blend"], "blend")
            self.assertFalse((work / ".wash_inputs.json").exists())


def _cli(root, *args):
    return subprocess.run(
        [sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", str(root),
         *args], cwd=REPO_ROOT, capture_output=True, text=True,
        stdin=subprocess.DEVNULL)


class TestPartialRunOfAnotherMember(unittest.TestCase):
    """Full run -> change B -> `run --account B` -> A's report warns."""
    MARGIN = ("BUYSELL 2024-06-10 10:00:00 XYZ.TO 200 CAD 10.00 -2000.00 0.00\n"
              "BUYSELL 2024-09-10 10:00:00 XYZ.TO -200 CAD 8.00 1600.00 0.00\n")
    CASH = "BUYSELL 2024-01-10 10:00:00 QQQ.TO 10 CAD 10.00 -100.00 0.00\n"

    def test_a_reports_stale_after_a_partial_run_of_b(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "taxjson.toml").write_text(
                '[settings]\nyear = 2024\ncountry = "canada"\n'
                'base_currency = "CAD"\nsource_currencies = []\n'
                '[accounts.margin]\ntype = "taxable"\n'
                '[accounts.cash]\ntype = "taxable"\n')
            for acct, text in (("margin", self.MARGIN), ("cash", self.CASH)):
                d = root / "inputs" / acct
                d.mkdir(parents=True)
                (d / f"{acct}.tt").write_text(text)
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            work = root / "work"
            from taxjson.lib.records import read_record
            self.assertIn("wash", read_record(work / "margin_gains_wash.json"))
            s0 = _cli(root, "sum", "--json")
            self.assertEqual(s0.returncode, 0, s0.stderr[-2000:])
            self.assertNotIn("stale", s0.stderr)
            t = time.time() - 30
            for f in work.iterdir():
                os.utime(f, (t, t))
            # A buy in cash inside margin's loss window (a superficial
            # loss across accounts), then a cash-only rerun: the blended
            # pass is skipped and margin's own books are untouched.
            with open(root / "inputs" / "cash" / "cash.tt", "a") as fh:
                fh.write("BUYSELL 2024-09-20 10:00:00 XYZ.TO 100 CAD 8.00 "
                         "-800.00 0.00\n")
            r = _cli(root, "run", "--account", "cash", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            s = _cli(root, "sum", "--json")
            # sum refuses them, in the run-state check's words alone: the
            # resolver's line no longer comes above the refusal (TJ-6003);
            # it finds margin's blend stale for cash's book all the same.
            self.assertEqual(s.returncode, 1, s.stderr)
            self.assertIn("did not finish a full run", s.stderr)
            self.assertNotIn("was built before", s.stderr)
            from taxjson.lib.report_model import stale_wash_inputs
            self.assertIn("cash_base.json", stale_wash_inputs(work / "margin_gains_wash.json"))
            # A full run brings the blend up to date: no warning.
            r = _cli(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            s2 = _cli(root, "sum", "--json")
            self.assertNotIn("stale", s2.stderr)


class TestAReplacedWashFile(unittest.TestCase):
    """TJ-6000: the wash file of the run before put back over the one the
    last run wrote, a newer file than every input, served its figures at
    exit 0: the filing commands refuse it, saying what it is."""

    START = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
             "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")

    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))

    def test_the_filing_commands_refuse_it(self):
        from _support.cli_inproc import inproc
        from _support.suite_projects import accounts_files_project
        from taxjson.lib.report_model import WASH_REPLACED
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(Path(td) / "p", files={"margin/a.tt": self.START})
            wash = root / "work" / "margin_gains_wash.json"

            def run():
                code, out, err = inproc(root, "run", "--no-input")
                self.assertEqual(code, 0, out[-1000:] + err[-1000:])

            def gain():
                code, out, err = inproc(root, "sum", "--json")
                self.assertEqual(code, 0, err[-1000:])
                return json.loads(out)["totals"]["realized"]
            run()
            self.assertEqual(gain(), 150)
            before = wash.read_bytes()
            (root / "inputs" / "margin" / "a.tt").write_text(
                self.START.replace("25 250", "35 350"))
            run()
            self.assertEqual(gain(), 250)
            wash.write_bytes(before)
            for cmd in ("sum", "form-export"):
                with self.subTest(cmd):
                    code, out, err = inproc(root, cmd, "--json")
                    self.assertEqual(code, 1, out[-500:])
                    self.assertIn(f"the wash-adjusted gains of margin (margin_gains_wash.json "
                                  f"{WASH_REPLACED}) are not the last full run's", err)
                    self.assertIn("A wash file in work/ was copied over or restored", err)
                    self.assertNotIn("--account", err)
            run()
            self.assertEqual(gain(), 250)


if __name__ == "__main__":
    unittest.main()
