"""An input edited (added, removed) after a full run's start and put back
before its end, with a stage of the run reading the edited version: the
start's and the end's fingerprints agree, so the books read clean, built
from a version of the file that is neither (TJ-6036). The run now compares
what each stage asked to build from (its record's input hashes, taxjson.toml's
too) with the start's, the end's and what its own stages wrote: such a file
is recorded as edited while the run read it, stale until the next full run.
What the run's own stages write and taxjson.toml's requires_taxjson raised by
its elections writer stay no edit. tobase.map, which every stage given
ticker.map reads with it, is declared beside it, and a version read through a
link changed and put back is found by the link's own path. Synthetic data
only: made-up tickers, amounts under 1,000."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# A gain of 150.00; edited, 250.00.
START = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
         "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
EDITED = START.replace("25 250", "35 350")
# A buy and a sale of another made-up ticker: a gain of 50.00.
OTHER = ("BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 -50 0\n"
         "BUYSELL 2025-05-05 10:00:00 ZZR.TO -5 CAD 20 100 0\n")
QT_HEAD = ("Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,"
           "Gross Amount,Commission,Net Amount,Currency,Account #,Activity Type,"
           "Account Type\n")
# The same gain of 150.00 as a Questrade export.
QT_START = (QT_HEAD
            + "2025-01-07 09:30:00 AM,2025-01-08 12:00:00 AM,Buy,ZZQ.TO,D,10,10.00,"
              "100.00,0.00,-100.00,CAD,1,Trades,Individual\n"
            + "2025-04-07 10:15:00 AM,2025-04-08 12:00:00 AM,Sell,ZZQ.TO,D,-10,25.00,"
              "250.00,0.00,250.00,CAD,1,Trades,Individual\n")
QT_EDITED = QT_START.replace("25.00,250.00,0.00,250.00", "35.00,350.00,0.00,350.00")
CHANGED = "changed while this run read them"
# Bought on two listings of one made-up security, sold on one: one pool
# through tobase.map's pair (a gain of 82.50), two without it (50.00).
TWO_LISTINGS = ("BUYSELL 2025-01-07 10:00:00 ZZQ.US 10 USD 10 -100 0\n"
                "BUYSELL 2025-01-08 10:00:00 ZZQ.TO 10 CAD 20 -200 0\n"
                "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
PAIR = "TOBASE ZZQ.US ZZQ.TO\n"
EDITED_SAID = "edited while that run read it: "


class _Runs(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_ok(self, root, *, before_parse=None, before_record=None):
        """`tjs run --no-input` in this process: `before_parse` called before
        the first pass parses the inputs, `before_record` once the stages are
        done, before the run records what the books were built from. Its
        stderr."""
        from taxjson.pipeline import run
        hooks = []
        for name, hook in (("_run_first_pass", before_parse), ("_run_finish", before_record)):
            if hook is not None:
                real = getattr(run, name)

                def wrapped(*a, _hook=hook, _real=real, **kw):
                    _hook()
                    return _real(*a, **kw)
                hooks.append(mock.patch.object(run, name, wrapped))
        for h in hooks:
            h.start()
        try:
            code, out, err = inproc_let_go(root, "run", "--no-input")
        finally:
            for h in hooks:
                h.stop()
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def refused(self, root, names):
        """`tjs sum --json` and `tjs form-export --json` refuse, naming
        `names` as edited while the last run read them."""
        for cmd in ("sum", "form-export"):
            code, out, err = inproc(root, cmd, "--json")
            self.assertEqual((code, out), (1, ""), err[-1000:])
            self.assertIn(EDITED_SAID + names, err)

    def realized(self, root):
        """`tjs sum --json`'s realized gain, the books clean."""
        code, out, err = inproc(root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc["totals"]["realized"]

    def put_back(self, root, rel, start, edited):
        """A run during which `rel` is `edited` from before the parse until the
        stages are done, then `start` again: the warning names it, the filing
        commands refuse, the next full run builds `start`'s figure, clean."""
        p = root / rel
        err = self.swapped(root, rel, lambda: p.write_text(edited), lambda: p.write_text(start))
        self.assertEqual(p.read_text(), start)
        return err

    def swapped(self, root, rel, edit, back):
        """A run during which `edit` is done before the parse and `back` once
        the stages are done: as `put_back`."""
        err = self.run_ok(root, before_parse=edit, before_record=back)
        self.assertIn(f"{CHANGED}: {rel}", err)
        self.assertIn("even with the file put back", err)
        self.refused(root, rel)
        self.assertNotIn(CHANGED, self.run_ok(root))
        return self.realized(root)


class TestAnInputPutBackBeforeTheEnd(_Runs):
    """TJ-6036: the start's and the end's fingerprints agree, the books were
    built from the version in between. Before, `tjs sum --json` exited 0,
    clean, with a realized gain of 250.0 where the inputs give 150.0."""

    def test_a_tt_file(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        self.assertEqual(self.put_back(root, "inputs/margin/a.tt", START, EDITED), 150)

    def test_a_broker_export(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/qt.csv": QT_START})
        self.assertEqual(self.put_back(root, "inputs/margin/qt.csv", QT_START, QT_EDITED), 150)

    def test_one_of_two_accounts(self):
        root = accounts_files_project(self.tmp / "p",
                                      accounts={"margin": "taxable", "second": "taxable"},
                                      files={"margin/a.tt": START, "second/b.tt": OTHER})
        self.assertEqual(self.put_back(root, "inputs/second/b.tt", OTHER,
                                       OTHER.replace("20 100", "30 150")), 200)

    def test_ticker_map(self):
        # A rename that moves the sale to another pool, taken out again.
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        self.assertEqual(self.put_back(root, "ticker.map", "", "GLOBAL ZZQ.TO ZZX.TO\n"), 150)

    def test_taxjson_toml(self):
        # The account made sheltered while the stages read the settings.
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        toml = (root / "taxjson.toml").read_text()
        self.assertEqual(self.put_back(root, "taxjson.toml", toml,
                                       toml.replace('type = "taxable"', 'type = "sheltered"')),
                         150)

    def test_tobase_map(self):
        # Its pair taken out while the stages read the map: two pools.
        root = self.two_listings()
        self.assertEqual(self.realized(root), 82.5)
        self.assertEqual(self.put_back(root, "tobase.map", PAIR, ""), 82.5)

    def test_tobase_map_read_through_the_effective_map(self):
        # A .tt RENAME makes the run write its effective map (ticker.map with
        # tobase.map's pairs) for the account's stages after the parse: the
        # pair taken out as the run writes it, and put back once the
        # account's stages are done, before the views' stages that read
        # ticker.map (the radar, the fees).
        from taxjson.lib import project_layout
        from taxjson.pipeline import run, stages
        root = self.two_listings("RENAME 2025-03-01 ZZR.TO ZZS.TO\n")
        self.assertTrue((root / "work" / project_layout.EFFECTIVE_MAP).is_file())
        tb, cross, account = root / "tobase.map", stages.stage_cross_listings, run.stage_account

        def emptied(*a, **kw):
            tb.write_text("")
            return cross(*a, **kw)

        def put_back(*a, **kw):
            try:
                return account(*a, **kw)
            finally:
                tb.write_text(PAIR)
        with mock.patch.object(stages, "stage_cross_listings", emptied), \
                mock.patch.object(run, "stage_account", put_back):
            err = self.run_ok(root)
        self.assertIn(f"{CHANGED}: tobase.map", err)
        self.refused(root, "tobase.map")
        self.assertNotIn(CHANGED, self.run_ok(root))
        self.assertEqual(self.realized(root), 82.5)

    def two_listings(self, more=""):
        """A run of TWO_LISTINGS (and `more`) beside tobase.map's PAIR,
        clean."""
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": TWO_LISTINGS + more})
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("source_currencies = []",
                                                 'source_currencies = ["USD"]'))
        (root / "tobase.map").write_text(PAIR)
        self.assertNotIn(CHANGED, self.run_ok(root))
        return root

    def test_a_file_added_and_removed(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        c = root / "inputs" / "margin" / "c.tt"
        err = self.run_ok(root, before_parse=lambda: c.write_text(OTHER),
                          before_record=c.unlink)
        self.assertIn(f"{CHANGED}: inputs/margin/c.tt", err)
        self.refused(root, "inputs/margin/c.tt")
        self.run_ok(root)
        self.assertEqual(self.realized(root), 150)


class TestALinkChangedAndPutBack(_Runs):
    """An input read through a link: a record names the file the link
    resolves to, so a link changed and put back while the run read the
    inputs left the version read under no input's path. The run looks it up
    under the link's own path too (TJ-6036)."""

    def setUp(self):
        super().setUp()
        outside = self.tmp / "outside"
        outside.mkdir()
        self.real, self.edited = outside / "real.tt", outside / "edited.tt"
        self.real.write_text(START)
        self.edited.write_text(EDITED)

    def linked(self):
        """A project whose inputs/margin/a.tt is a link to `real`, its run
        clean at 150.00."""
        root = accounts_files_project(self.tmp / "p")
        os.symlink(self.real, root / "inputs" / "margin" / "a.tt")
        self.assertNotIn(CHANGED, self.run_ok(root))
        self.assertNotIn(CHANGED, self.run_ok(root))
        self.assertEqual(self.realized(root), 150)
        return root, root / "inputs" / "margin" / "a.tt"

    def test_the_link_made_a_file(self):
        root, a = self.linked()

        def edit():
            a.unlink()
            a.write_text(EDITED)

        def back():
            a.unlink()
            os.symlink(self.real, a)
        self.assertEqual(self.swapped(root, "inputs/margin/a.tt", edit, back), 150)

    def test_the_link_pointed_elsewhere(self):
        root, a = self.linked()

        def edit():
            a.unlink()
            os.symlink(self.edited, a)

        def back():
            a.unlink()
            os.symlink(self.real, a)
        self.assertEqual(self.swapped(root, "inputs/margin/a.tt", edit, back), 150)

    def test_a_file_made_a_link(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        a = root / "inputs" / "margin" / "a.tt"

        def edit():
            a.unlink()
            os.symlink(self.edited, a)

        def back():
            a.unlink()
            a.write_text(START)
        self.assertEqual(self.swapped(root, "inputs/margin/a.tt", edit, back), 150)

    def test_the_links_file_edited(self):
        root, _a = self.linked()
        self.assertEqual(self.swapped(root, "inputs/margin/a.tt",
                                      lambda: self.real.write_text(EDITED),
                                      lambda: self.real.write_text(START)), 150)


class TestNoVersionInBetween(_Runs):
    """What the run's own stages write, and a file edited and put back before
    any stage read it, leave the books clean (TJ-6036)."""

    def test_put_back_before_any_stage_read_it(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": START})
        p = root / "inputs" / "margin" / "a.tt"

        def both():
            p.write_text(EDITED)
            p.write_text(START)
        self.assertNotIn(CHANGED, self.run_ok(root, before_parse=both))
        self.assertEqual(self.realized(root), 150)

    def test_requires_taxjson_raised_by_the_runs_elections_writer(self):
        # The demo's spin-off election saved again by the run's own stage
        # (lib/elections_save `update`, as its prompt saves an answer) in a
        # project an older taxjson made: its writer raises requires_taxjson
        # in taxjson.toml while the stages read it, the stages after it read
        # the raised file. Neither is an edit (TJ-5994, TJ-6036).
        import re
        from taxjson.lib import elections_save
        from taxjson.pipeline import stages
        code, _out, err = inproc(self.tmp, "init", "--demo", str(self.tmp / "demo"))
        self.assertEqual(code, 0, err[-1000:])
        root = self.tmp / "demo" / "2024"
        toml = root / "taxjson.toml"
        older, n = re.subn(r'^requires_taxjson\s*=\s*"[^"]*"', 'requires_taxjson = ">=0.27.1"',
                           toml.read_text(), flags=re.M)
        self.assertEqual(n, 1)
        toml.write_text(older)
        elections = self.tmp / "demo" / "inputs" / "margin" / "elections.json"
        real = stages.run_to_file

        def the_tool_saves(cmd, out, **kw):
            if ("--elections" in cmd and Path(cmd[cmd.index("--elections") + 1]).resolve()
                    == elections.resolve()):
                def note(man):
                    for rec in man.records.values():
                        rec.notes = "saved by the run's own stage"
                    return True
                elections_save.update(elections, note, by="tjs run")
            return real(cmd, out, **kw)
        with mock.patch.object(stages, "run_to_file", the_tool_saves):
            err = self.run_ok(root)
        self.assertNotEqual(toml.read_text(), older)        # (raised)
        self.assertNotIn(CHANGED, err)
        code, out, err = inproc(root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        self.assertTrue(json.loads(out)["books_state"]["clean"])


class TestTheRule(unittest.TestCase):
    """lib/checklist `_read_in_between` through record_input_fingerprint: a
    version a stage asked with that is none of the start's, the end's or the
    run's own stages' is an edit; each of those is not (TJ-6036)."""

    def setUp(self):
        import hashlib
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(Path(tmp.name) / "p",
                                           files={"margin/a.tt": START})
        self.tt = self.root / "inputs" / "margin" / "a.tt"
        self.cfg = {"settings": {"year": 2025, "country": "canada"},
                    "accounts": {"margin": {"type": "taxable"}}}
        self.digest = lambda text: hashlib.sha256(text.encode()).hexdigest()

    def edited(self, asked, own=None, config=None):
        """What record_input_fingerprint finds edited when a stage asked to
        build from a.tt in the versions `asked` (texts, None: no file)."""
        from taxjson.lib.checklist import VersionsRead, input_fingerprint, record_input_fingerprint
        started = input_fingerprint(self.root, self.cfg)
        versions = {None if t is None else self.digest(t) for t in asked}
        read = VersionsRead({str(self.tt.resolve()): versions}, config,
                            {"inputs/margin/a.tt": {self.digest(t) for t in own or ()}})
        return record_input_fingerprint(self.root, self.cfg, started=started, read=read)

    def test_the_start_s_version(self):
        self.assertEqual(self.edited([START]), [])

    def test_a_version_in_between(self):
        self.assertEqual(self.edited([START, EDITED]), ["inputs/margin/a.tt"])
        self.assertEqual(self.edited([None]), ["inputs/margin/a.tt"])

    def test_a_version_the_run_s_own_stage_wrote(self):
        self.assertEqual(self.edited([START, EDITED], own=[EDITED]), [])

    def test_none_without_read(self):
        from taxjson.lib.checklist import input_fingerprint, record_input_fingerprint
        started = input_fingerprint(self.root, self.cfg)
        self.assertEqual(record_input_fingerprint(self.root, self.cfg, started=started), [])

    def test_the_stage_s_own_writes_are_kept(self):
        # RunWrites `watch`: each version a stage whose writers alone changed
        # the file found or left; none of one changed outside them.
        from taxjson.lib import crypto_sends as CS
        from taxjson.lib.checklist import RunWrites
        from taxjson.lib.records import sha256_file
        sends = self.root / "inputs" / "margin" / "sends.json"
        (self.root / "work").mkdir(exist_ok=True)
        CS.save_decisions(sends, {"sends": {}})
        first = sha256_file(sends)
        w = RunWrites()
        with w.watch(self.root, [sends]):
            CS.save_decisions(sends, {"sends": {"cb-1": {"decision": "self"}}})
            middle = sha256_file(sends)
            CS.save_decisions(sends, {"sends": {"cb-1": {"decision": "gift"}}})
        kept = {first, middle, sha256_file(sends)}
        self.assertEqual(w.own["inputs/margin/sends.json"], kept)
        with w.watch(self.root, [sends]):
            sends.write_text('{"sends": {}}\n')         # (by hand: no writer's)
        self.assertEqual(w.own["inputs/margin/sends.json"], kept)
        w.begin()
        self.assertEqual(w.own, {})


if __name__ == "__main__":
    unittest.main()
