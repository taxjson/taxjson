"""What a full run records the books were built from when an input changes
while it reads them. An election, a send decision or a crypto_sends.tt saved
during the run was recorded as what the books were built from (the three
were exempt by name), and so was taxjson.toml edited between the run's read
of its settings and its first fingerprint: only the run's own stages' writes
are exempt now, and the settings are fingerprinted as parsed (TJ-5994). An
input edited while the run read it was recorded with its starting digest, so
putting the file back made the books read clean (TJ-6001). Synthetic data
only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _paths import SRC
from _style import CapturedWidth
from _support.cli_inproc import inproc
from _support.crypto_sends import _project as crypto_project
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


START = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
         "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
EDITED = START.replace("25 250", "35 350")
BUY = "BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 -50 0\n"
SELL_ONLY = "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n"
# A demo spin-off and the election the demo saves for it (`tjs init --demo`).
SPIN = "20240603-parnt-spnco-3509"
# A Coinbase send of the crypto fixture (tests/_support/crypto_sends).
BTC_ID = "cb-20250801T080000-BTC-0.001"
CHANGED = "changed while this run read them"


def add_an_account(toml: Path) -> None:
    """A sheltered account added to taxjson.toml (it has no inputs)."""
    toml.write_text(toml.read_text() + '\n[accounts.tfsa]\ntype = "sheltered"\n')


def shelter(toml: Path) -> None:
    """taxjson.toml's taxable account made sheltered: an edit of settings
    the run reads."""
    toml.write_text(toml.read_text().replace('type = "taxable"', 'type = "sheltered"'))


class _Runs(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_ok(self, root, *, before_record=None, before_parse=None, before_lock=None):
        """`tjs run --no-input` in this process, each hook called at its
        point: before the run records what the books were built from (its
        stages done), before the first pass parses the inputs, before the
        run takes its lock (its settings read). Its stderr."""
        from taxjson.pipeline import run
        hooks = []
        for name, hook in (("_run_finish", before_record), ("_run_first_pass", before_parse),
                           ("_acquire_run_lock", before_lock)):
            if hook is not None:
                real = getattr(run, name)

                def wrapped(*a, _hook=hook, _real=real, **kw):
                    _hook()
                    return _real(*a, **kw)
                hooks.append(mock.patch.object(run, name, wrapped))
        for h in hooks:
            h.start()
        try:
            code, out, err = inproc(root, "run", "--no-input")
        finally:
            for h in hooks:
                h.stop()
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def refused(self, root, said):
        code, out, err = inproc(root, "sum", "--json")
        self.assertEqual(code, 1, out[-500:] + err[-500:])
        self.assertIn(said, err)

    def clean(self, root):
        from taxjson.lib.checklist import inputs_changed
        from taxjson.pipeline.config import load_config
        self.assertEqual(inputs_changed(root, load_config(root)), "")
        code, out, err = inproc(root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc


class TestTheRulesOfTheRunsOwnWrites(unittest.TestCase):
    """TJ-5994: a file one of the run's own stages wrote is no edit; a change
    before the first such stage, between two or after the last is."""

    def edited(self, started, now, writes=None):
        from taxjson.lib.checklist import _edited_during_run
        return _edited_during_run(started, now, writes)

    def test_a_stage_s_own_write_is_no_edit(self):
        e = "inputs/margin/elections.json"
        self.assertEqual(self.edited({e: "s"}, {e: "w"}, {e: [("s", "w")]}), [])
        self.assertEqual(self.edited({}, {e: "w"}, {e: [(None, "w")]}), [])
        self.assertEqual(self.edited({e: "s"}, {e: "w"}, {e: [("s", "s"), ("s", "w")]}), [])

    def test_a_change_outside_the_stages_is(self):
        e = "inputs/margin/elections.json"
        for writes, now, why in (
                ({e: [("s", "w")]}, "x", "after the last stage"),
                ({e: [("s", "w"), ("x", "x")]}, "x", "between two stages"),
                ({e: [("x", "w")]}, "w", "before the first stage"),
                ({e: [("s", "w")]}, None, "removed after the stage")):
            with self.subTest(why):
                now_fp = {} if now is None else {e: now}
                self.assertEqual(self.edited({e: "s"}, now_fp, writes), [e])

    def test_no_name_is_exempt(self):
        # elections.json, sends.json, manifest.json and crypto_sends.tt were
        # exempt by name: changed with no stage of the run writing them, each
        # is an edit, as any input is.
        keys = ["inputs/a/elections.json", "inputs/a/manifest.json", "inputs/c/sends.json",
                "inputs/c/crypto_sends.tt", "inputs/a/x.csv"]
        self.assertEqual(self.edited({k: "s" for k in keys}, {k: "t" for k in keys}),
                         sorted(keys))

    def test_only_the_inputs_folders_are_watched(self):
        # The crypto_sends.tt a project of shared exports generates in work/
        # is no input the fingerprint keys: never watched.
        from taxjson.lib import crypto_sends as CS
        from taxjson.lib.checklist import RunWrites
        with tempfile.TemporaryDirectory() as td:
            root = accounts_files_project(Path(td) / "p", accounts={"c": "taxable"})
            sends = root / "inputs" / "c" / "sends.json"
            gen = root / "work" / "crypto_sends" / "c" / "crypto_sends.tt"
            gen.parent.mkdir(parents=True)
            gen.write_text("# generated\n")
            w = RunWrites()
            with w.watch(root, [sends, gen]):
                CS.save_decisions(sends, {"sends": {}})
                gen.write_text("# generated again\n")
            self.assertEqual(list(w.seen), ["inputs/c/sends.json"])
            (before, after), = w.seen["inputs/c/sends.json"]
            self.assertIsNone(before)
            self.assertIsNotNone(after)
            w.begin()
            self.assertEqual(w.seen, {})


class TestOnlyTheStagesWritersWritesAreItsOwn(unittest.TestCase):
    """TJ-6035: a watched input changed inside a stage counted as the stage's
    own write, whoever wrote it (another shell's `tjs crypto-sends --set`
    while any crypto account's stage ran, a `tjs elections --set` while the
    corporate-action prompt waited): only what the stage's writers journal,
    each from the file as the last write left it, is."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(Path(tmp.name) / "p", accounts={"c": "taxable"})
        self.sends = self.root / "inputs" / "c" / "sends.json"
        (self.root / "work").mkdir(exist_ok=True)       # (the run's: its journals go there)

    def seen(self, *writes):
        """RunWrites' entry for sends.json after a stage that made `writes`
        (each called in turn), and whether the run finds it edited."""
        from taxjson.lib.checklist import RunWrites, _edited_during_run, _input_digest
        w = RunWrites()
        start = _input_digest(self.root, self.sends)
        with w.watch(self.root, [self.sends]):
            for write in writes:
                write()
        end = _input_digest(self.root, self.sends)
        key = "inputs/c/sends.json"
        return bool(_edited_during_run({key: start} if start else {},
                                       {key: end} if end else {}, w.seen))

    def by_the_stage(self, decision="gift"):
        """The stage's writer, in the run's process."""
        from taxjson.lib import crypto_sends as CS
        return lambda: CS.save_decisions(self.sends, {"sends": {BTC_ID: {"decision": decision}}})

    def by_another_shell(self, decision="self"):
        """The writer, in another process: no run's journal to write to."""
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV

        def write():
            with mock.patch.dict(os.environ):
                os.environ.pop(RUN_WRITES_ENV, None)
                self.by_the_stage(decision)()
        return write

    def by_hand(self):
        return lambda: self.sends.write_text('{"sends": {}}\n')

    def test_the_stage_s_writers(self):
        self.assertFalse(self.seen())
        self.assertFalse(self.seen(self.by_the_stage()))
        self.assertFalse(self.seen(self.by_the_stage(), self.by_the_stage("self")))

    def test_anyone_else(self):
        for why, writes in (
                ("another shell", (self.by_another_shell(),)),
                ("by hand", (self.by_hand(),)),
                ("after the stage's write", (self.by_the_stage(), self.by_another_shell())),
                ("before the stage's write", (self.by_another_shell(), self.by_the_stage()))):
            with self.subTest(why):
                self.sends.unlink(missing_ok=True)
                self.assertTrue(self.seen(*writes))

    def test_what_is_not_a_journal_is_not_written(self):
        # Only an existing regular file of this user's named as a journal is,
        # never made, nor written through a link (TJ-6035).
        from taxjson.lib.fingerprint_record import (RUN_WRITES_ENV, RUN_WRITES_PREFIX,
                                                    note_run_write)
        work = self.root / "work"
        other = self.root / "journal"                  # not a journal's name
        other.write_text("")
        target = work / "target.jsonl"
        target.write_text("")
        link = work / f"{RUN_WRITES_PREFIX}link.jsonl"
        link.symlink_to(target)
        folder = work / f"{RUN_WRITES_PREFIX}dir.jsonl"
        folder.mkdir()
        fifo = work / f"{RUN_WRITES_PREFIX}fifo.jsonl"
        os.mkfifo(fifo)
        reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)     # (one that would read it)
        self.addCleanup(os.close, reader)
        none = work / f"{RUN_WRITES_PREFIX}none.jsonl"
        for value in (other, f"{os.getpid()}:{other}", link, folder, fifo, none):
            with self.subTest(str(value)), mock.patch.dict(os.environ,
                                                           {RUN_WRITES_ENV: str(value)}):
                note_run_write(self.sends, None, b"{}")
        self.assertEqual((other.read_text(), target.read_text()), ("", ""))
        self.assertFalse(none.exists())
        try:
            got = os.read(reader, 100)
        except BlockingIOError:
            got = b""
        self.assertEqual(got, b"")                           # nothing was written to it
        # A journal of another user's: not written either.
        theirs = work / f"{RUN_WRITES_PREFIX}theirs.jsonl"
        theirs.write_text("")
        with mock.patch.dict(os.environ, {RUN_WRITES_ENV: str(theirs)}), \
                mock.patch("os.getuid", return_value=os.getuid() + 1):
            note_run_write(self.sends, None, b"{}")
        self.assertEqual(theirs.read_text(), "")
        with mock.patch.dict(os.environ, {RUN_WRITES_ENV: str(theirs)}):
            note_run_write(self.sends, None, b"{}")
        self.assertEqual(len(theirs.read_text().splitlines()), 1)   # (the user's own is)

    def test_the_journal_is_in_work_and_a_killed_stage_s_is_swept(self):
        # Not in the system temp folder: a stage killed midway leaves its
        # journal in the project, and the next run removes it as it starts.
        from taxjson.lib.checklist import RunWrites
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV, RUN_WRITES_PREFIX
        work = self.root / "work"
        w = RunWrites()
        with w.watch(self.root, [self.sends]):
            journal = Path(os.environ[RUN_WRITES_ENV])
            self.assertEqual(journal.parent, work)
            self.assertTrue(journal.name.startswith(RUN_WRITES_PREFIX))
            self.assertTrue(journal.is_file())
            left = work / f"{RUN_WRITES_PREFIX}left.jsonl"
            left.write_bytes(journal.read_bytes())
        self.assertFalse(journal.exists())
        self.assertTrue(left.exists())
        kept = work / "kept.jsonl"
        kept.write_text("")
        w.begin(work)
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["kept.jsonl"])

    def test_a_journal_that_is_not_utf8_is_none(self):
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV

        def garble():
            with open(os.environ[RUN_WRITES_ENV], "ab") as f:
                f.write(b"\xff\xfe\n")
        self.assertTrue(self.seen(self.by_the_stage(), garble))

    def test_the_bytes_the_writer_wrote(self):
        # A save landing between the writer's write and its journal line is
        # not taken for the stage's own: the line holds the bytes it wrote.
        from taxjson.lib import fingerprint_record as FR
        real = FR.note_run_write

        def late(*args):
            self.sends.write_text('{"sends": {}}\n')
            real(*args)
        with mock.patch.object(FR, "note_run_write", late):
            self.assertTrue(self.seen(self.by_the_stage()))

    def in_a_child(self, *, grandchild=False, inherit=True):
        """The stage's writer in a process the run started (with a launcher
        between them: `grandchild`), in the environment it inherits; or
        (`inherit` False) in one with no run's journal."""
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV
        write = ("import json, sys; from pathlib import Path; "
                 "from taxjson.lib import crypto_sends as CS; "
                 "CS.save_decisions(Path(sys.argv[1]), json.loads(sys.argv[2]))")
        launch = ("import subprocess, sys; "
                  "subprocess.run([sys.executable, '-P', '-c', sys.argv[1], *sys.argv[2:]], "
                  "check=True)")
        doc = json.dumps({"sends": {BTC_ID: {"decision": "gift"}}})

        def run():
            env = dict(os.environ, PYTHONPATH=str(SRC))
            if not inherit:
                env.pop(RUN_WRITES_ENV, None)
            argv = ([sys.executable, "-P", "-c", launch, write] if grandchild
                    else [sys.executable, "-P", "-c", write])
            subprocess.run(argv + [str(self.sends), doc], env=env, check=True,
                           capture_output=True, timeout=120)
        return run

    def test_a_writer_in_a_child_process(self):
        for own, how in ((True, {}), (True, {"grandchild": True}), (False, {"inherit": False})):
            with self.subTest(**how):
                self.sends.unlink(missing_ok=True)
                self.assertEqual(self.seen(self.in_a_child(**how)), not own)

    def test_no_journal(self):
        # (none could be made: a change in the stage is not taken for its own)
        with mock.patch("tempfile.mkstemp", side_effect=OSError("no space")):
            self.assertTrue(self.seen(self.by_the_stage()))
            self.assertFalse(self.seen())


class TestADecisionSavedDuringTheRun(_Runs):
    """TJ-5994: elections.json, sends.json and crypto_sends.tt changed after
    the run's stages read them leave the books stale; what the run's own
    stages write does not."""

    def test_an_elections_file_saved_during_the_run(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        elections = root / "inputs" / "margin" / "elections.json"
        err = self.run_ok(root, before_record=lambda: elections.write_text(json.dumps(
            {"elections": {"20250301-zzq-zzr-0001": {"election": "rename"}}})))
        self.assertIn(f"{CHANGED}: inputs/margin/elections.json", err)
        self.refused(root, "edited while that run read it: inputs/margin/elections.json")
        self.run_ok(root)
        self.clean(root)

    def test_the_demo_s_spin_off_election(self):
        code, _out, err = inproc(self.tmp, "init", "--demo", str(self.tmp / "demo"))
        self.assertEqual(code, 0, err[-1000:])
        root = self.tmp / "demo" / "2024"
        elections = self.tmp / "demo" / "inputs" / "margin" / "elections.json"
        from taxjson.pipeline import stages
        real = stages.run_to_file

        from taxjson.lib.corp_actions import Manifest

        def margins(cmd):
            """`cmd` runs the corp-action tool on margin's elections file."""
            return ("--elections" in cmd and Path(cmd[cmd.index("--elections") + 1]).resolve()
                    == elections.resolve())

        def the_tool_saves(cmd, out, **kw):
            # As the corp-action tool saves an answer given at its prompt
            # (lib/elections_save `update`): the run's own write, never an edit.
            if margins(cmd):
                def note(man):
                    man.records[SPIN].notes = "saved by the run's own stage"
                    return True
                Manifest.update(elections, note)
            return real(cmd, out, **kw)
        with mock.patch.object(stages, "run_to_file", the_tool_saves):
            err = self.run_ok(root)
        self.assertNotIn(CHANGED, err)
        before = self.clean(root)
        # Saved by hand while the tool ran, after it read the file: an edit
        # (TJ-6035: inside the stage, it was the stage's own write).

        def saved_meanwhile(cmd, out, **kw):
            done = real(cmd, out, **kw)
            if margins(cmd):
                doc = json.loads(elections.read_text())
                doc["elections"][SPIN]["notes"] = "saved from another shell"
                elections.write_text(json.dumps(doc, indent=1))
            return done
        with mock.patch.object(stages, "run_to_file", saved_meanwhile):
            err = self.run_ok(root)
        self.assertIn(f"{CHANGED}: inputs/margin/elections.json", err)
        self.refused(root, "edited while that run read it: inputs/margin/elections.json")
        self.run_ok(root)
        self.clean(root)

        def set_rollover():
            # `tjs elections margin --set ...=rollover_s_86_1` from another
            # shell, once margin's corporate actions are booked.
            doc = json.loads(elections.read_text())
            doc["elections"][SPIN].update(election="rollover_s_86_1",
                                          hints={"allocated_acb_cad": 100})
            elections.write_text(json.dumps(doc, indent=1))
        err = self.run_ok(root, before_record=set_rollover)
        self.assertIn(f"{CHANGED}: inputs/margin/elections.json", err)
        self.refused(root, "edited while that run read it: inputs/margin/elections.json")
        # The next run applies the saved election: other figures, clean.
        self.run_ok(root)
        after = self.clean(root)
        self.assertNotEqual(before["totals"], after["totals"])

    def test_a_send_decision_and_crypto_sends_tt_saved_during_the_run(self):
        root, _home = crypto_project(self.tmp)
        # (without the QZL rows, whose prices are in no cache of this process)
        ledger = root / "inputs" / "crypto" / "kr_ledgers.csv"
        ledger.write_text("".join(ln for ln in ledger.read_text().splitlines(keepends=True)
                                  if ",QZL," not in ln))
        self.run_ok(root)
        code, _out, err = inproc(root, "crypto-sends", "crypto", "--set", f"{BTC_ID}=gift")
        self.assertEqual(code, 0, err[-1000:])
        # The run writes crypto_sends.tt from the decision: its own write.
        tt = root / "inputs" / "crypto" / "crypto_sends.tt"
        self.assertNotIn("BTC -0.001", tt.read_text() if tt.exists() else "")
        err = self.run_ok(root)
        self.assertIn("BUYSELL 2025-08-01 08:00:00 BTC -0.001", tt.read_text())
        self.assertNotIn(CHANGED, err)
        self.clean(root)
        sends = root / "inputs" / "crypto" / "sends.json"

        def save_both():
            doc = json.loads(sends.read_text())
            doc["sends"][BTC_ID]["decision"] = "self"
            sends.write_text(json.dumps(doc, indent=1))
            tt.write_text(tt.read_text() + "# saved by hand\n")
        err = self.run_ok(root, before_record=save_both)
        self.assertIn(CHANGED, err)
        self.refused(root, "edited while that run read it: inputs/crypto/crypto_sends.tt, "
                           "inputs/crypto/sends.json")

    def test_a_send_decision_saved_while_its_stage_runs(self):
        # TJ-6035: `tjs crypto-sends crypto --set ...=gift` from another shell
        # once the stage read sends.json, before it ends: the books lack the
        # gift, and the run recorded them as built from it.
        from taxjson.lib import crypto_sends as CS
        from taxjson.lib.fingerprint_record import RUN_WRITES_ENV
        from taxjson.pipeline import stages
        root, _home = crypto_project(self.tmp)
        ledger = root / "inputs" / "crypto" / "kr_ledgers.csv"
        ledger.write_text("".join(ln for ln in ledger.read_text().splitlines(keepends=True)
                                  if ",QZL," not in ln))
        self.run_ok(root)
        sends = root / "inputs" / "crypto" / "sends.json"
        real = stages._crypto_sends_stage

        def decided_meanwhile(*a, **kw):
            done = real(*a, **kw)
            with mock.patch.dict(os.environ):
                os.environ.pop(RUN_WRITES_ENV, None)     # (another process)
                CS.record_decision(sends, BTC_ID, "gift")
            return done
        with mock.patch.object(stages, "_crypto_sends_stage", decided_meanwhile):
            err = self.run_ok(root)
        self.assertIn(f"{CHANGED}: inputs/crypto/sends.json", err)
        tt = root / "inputs" / "crypto" / "crypto_sends.tt"
        self.assertNotIn("BTC -0.001", tt.read_text() if tt.exists() else "")
        self.refused(root, "edited while that run read it: inputs/crypto/sends.json")
        self.run_ok(root)
        self.assertIn("BUYSELL 2025-08-01 08:00:00 BTC -0.001", tt.read_text())
        self.clean(root)

    def test_settings_edited_before_the_run_took_its_lock(self):
        # The run reads taxjson.toml, then takes its lock and fingerprints
        # the inputs: an edit in between was recorded as what it read.
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        err = self.run_ok(root, before_lock=lambda: shelter(root / "taxjson.toml"))
        self.assertIn(f"{CHANGED}: taxjson.toml", err)
        self.refused(root, "edited while that run read it: taxjson.toml")

    def test_settings_edited_while_the_run_parsed_them(self):
        # Which bytes the settings came from is not known: stale.
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        from taxjson.pipeline import run
        real = run.load_config
        edited = []

        def parsed_then_edited(*a, **kw):
            cfg = real(*a, **kw)
            if not edited:
                shelter(root / "taxjson.toml")
                edited.append(1)
            return cfg
        with mock.patch.object(run, "load_config", parsed_then_edited):
            err = self.run_ok(root)
        self.assertIn(f"{CHANGED}: taxjson.toml", err)
        self.refused(root, "edited while that run read it: taxjson.toml")


class TestAnInputPutBack(_Runs):
    """TJ-6001: an input edited, added or removed while the run read it stays
    stale until the next full run, put back as it was or not."""

    def test_edited_then_put_back(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        p = root / "inputs" / "margin" / "a.tt"
        err = self.run_ok(root, before_parse=lambda: p.write_text(EDITED))
        self.assertIn(f"{CHANGED}: inputs/margin/a.tt", err)
        self.assertIn("The books may hold either version", err)
        self.refused(root, "edited while that run read it: inputs/margin/a.tt")
        p.write_text(START)
        self.refused(root, "edited while that run read it: inputs/margin/a.tt")
        self.run_ok(root)
        self.assertEqual(self.clean(root)["totals"]["realized"], 150)

    def test_a_start_that_cannot_be_fingerprinted_is_said(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        from taxjson.lib import checklist

        def unreadable(*_a, **_k):
            raise OSError("synthetic read error")
        with mock.patch.object(checklist, "started_fingerprint", unreadable):
            err = self.run_ok(root)
        self.assertIn("could not fingerprint the inputs as this run starts: synthetic read error", err)
        self.assertIn("This run cannot tell an input edited while it reads them", err)

    def test_added_then_removed_and_removed_then_put_back(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START,
                                                             "margin/b.tt": BUY})
        b, c = root / "inputs" / "margin" / "b.tt", root / "inputs" / "margin" / "c.tt"

        def both():
            b.unlink()
            c.write_text(BUY.replace("ZZR", "ZZS"))
        err = self.run_ok(root, before_parse=both)
        self.assertIn(f"{CHANGED}: inputs/margin/b.tt, inputs/margin/c.tt", err)
        b.write_text(BUY)
        c.unlink()
        self.refused(root, "edited while that run read it: inputs/margin/b.tt, "
                           "inputs/margin/c.tt")


class TestTheMarkOutlivesAWriteCommandsOwnFiles(_Runs):
    """A write flag leaves out the changes of the files it writes itself
    (cli/books_state `write_keeps`), but not the run's mark on one of them:
    the run found it, and the command's write after the run never makes it
    (TJ-5994, TJ-6001)."""

    def marked(self, name):
        root = accounts_files_project(self.tmp / name, files={"margin/a.tt": SELL_ONLY})
        p = root / name
        kept = p.read_text()
        if name == "taxjson.toml":
            # (between the settings' parse and the run's lock)
            err = self.run_ok(root, before_lock=lambda: add_an_account(p))
        else:
            err = self.run_ok(root, before_parse=lambda: p.write_text("# a comment\n"))
        self.assertIn(f"{CHANGED}: {name}", err)
        p.write_text(kept)
        self.refused(root, f"edited while that run read it: {name}")
        return root

    def test_find_missing_history_writes_nothing(self):
        root = self.marked("taxjson.toml")
        code, out, err = inproc(root, "find-missing-history", "--write-missing-history")
        self.assertEqual(code, 1, out[-500:] + err[-500:])
        self.assertIn("edited while that run read it: taxjson.toml", err)
        self.assertFalse((root / "inputs" / "margin" / "missing_history.tt").exists())

    def test_ticker_map_suggest_writes_nothing(self):
        root = self.marked("ticker.map")
        before = (root / "ticker.map").read_bytes()
        code, out, err = inproc(root, "ticker-map", "--suggest", "--write")
        self.assertEqual(code, 1, out[-500:] + err[-500:])
        self.assertIn("edited while that run read it: ticker.map", err)
        self.assertEqual((root / "ticker.map").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
