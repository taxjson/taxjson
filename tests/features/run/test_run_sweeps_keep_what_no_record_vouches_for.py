"""The run's sweeps remove a file only as its own record says taxjson wrote
it, and move any other to work/kept/, named (backlog TJ-6194): never by its
name, nor by the record of the output it sits beside.

- A parse's transfer evidence of yours (no record), its export taken out:
  moved aside (it went with the parse); the parse's notes of yours too.
- Notes of yours beside the books of an account renamed: moved aside.
- An older taxjson's files (a `.bump` in work/.deps/, a marker, the code
  stamp), on the first run that lists: moved aside, one line naming them.
- reports/fx_cash.rpt of yours, which the run does not write: moved aside,
  named once (never also said removed); reports/run_summary.json of yours,
  which the run writes again: moved aside, named so. An older taxjson's
  summary (a work/ holding no note of taxjson's): replaced, as that
  taxjson's runs did, nothing moved.
- A retired watchlist in reports/exports/: moved aside, named.
- A crypto account's transfer evidence of yours, its exchange's export taken
  out: moved aside, named.

All data synthetic."""
import json
import os
import unittest
from pathlib import Path

import _paths
from _support.cli_clean_files import plant
from _support.cli_command_runs import _tjs
from _support.suite_projects import accounts_files_project, taxable_tt_project
from _tmpfiles import private_dir

from taxjson.lib import records as R

EXAMPLES = _paths.REPO / "examples"
_TRADES = ("BUYSELL 2025-01-08 10:00:00 ZZQA.TO 100 CAD 10 -1000 0\n"
           "BUYSELL 2025-03-04 10:00:00 ZZQA.TO -40 CAD 12 480 0\n")


def _run(test: unittest.TestCase, root: Path, code: int = 0) -> str:
    r = _tjs(root, "run", "--no-input")
    test.assertEqual(r.returncode, code, r.stdout[-3000:] + r.stderr[-3000:])
    return " ".join((r.stdout + r.stderr).split())


def _yours(p: Path, text: str) -> Path:
    """`p` holding `text`, with no record of taxjson's (a file of yours)."""
    plant(p, text)
    rp = R.record_path(p)
    if rp.is_file():
        rp.unlink()
    return p


class TestAParsesFilesOfYours(unittest.TestCase):

    def test_moved_aside_with_the_export_taken_out(self):
        root = taxable_tt_project(Path(private_dir()) / "p", year=2024,
                                  tt=_TRADES.replace("2025-", "2024-"))
        plant(root / "inputs/margin/ib.csv", (EXAMPLES / "ib_demo.csv").read_text())
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text().replace("source_currencies = []\n",
                                               'source_currencies = ["USD"]\n'))
        _run(self, root)
        self.assertTrue((root / "work/margin_ib.json").is_file())
        ev = _yours(root / "work/margin_ib_transfers.json", '{"my": "custody notes"}\n')
        notes = _yours(root / "work/margin_ib.json.diag", "my parse notes\n")
        (root / "inputs/margin/ib.csv").unlink()
        said = _run(self, root)
        self.assertFalse((root / "work/margin_ib.json").exists())
        for p, text in ((ev, '{"my": "custody notes"}\n'), (notes, "my parse notes\n")):
            self.assertFalse(p.exists(), p.name)
            self.assertEqual((root / "work/kept" / p.name).read_text(), text)
            self.assertIn(f"work/{p.name} -> work/kept/{p.name}", said)


class TestNotesBesideAnAccountsBooks(unittest.TestCase):

    def test_moved_aside_with_the_account_renamed(self):
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        notes = _yours(root / "work/margin_gains.json.diag", "my gains notes\n")
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text().replace("[accounts.margin]", "[accounts.second]"))
        (root / "inputs/margin").rename(root / "inputs/second")
        said = _run(self, root)
        self.assertFalse((root / "work/margin_gains.json").exists())
        self.assertFalse(notes.exists())
        self.assertEqual((root / "work/kept/margin_gains.json.diag").read_text(),
                         "my gains notes\n")
        self.assertIn("work/margin_gains.json.diag -> work/kept/margin_gains.json.diag", said)


class TestAnOlderTaxjsonsFiles(unittest.TestCase):

    def test_moved_aside_on_the_first_listing_run(self):
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        old = {"work/.deps/margin_base.json.bump": "1\n",
               "work/.wash_inputs.json": "{}\n",
               "work/.code_fingerprint": "0123abcd\n"}
        for rel, text in old.items():
            plant(root / rel, text)
        said = _run(self, root)
        for rel, text in old.items():
            self.assertFalse((root / rel).exists(), rel)
            self.assertEqual((root / "work/kept" / Path(rel).name).read_text(), text)
        self.assertIn("moved 3 file(s) an older taxjson kept in work/", said)

    def test_a_later_run_leaves_the_code_stamp_as_tjs_clean_does(self):
        """After the first run that lists, a file at the code stamp's name
        is no older taxjson's: the run leaves it, as `tjs clean` does."""
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        stamp = plant(root / "work/.code_fingerprint", "my code note\n")
        _run(self, root)
        self.assertEqual(stamp.read_text(), "my code note\n")
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(stamp.read_text(), "my code note\n")


class TestReportsTheRunDoesNotWrite(unittest.TestCase):

    def test_yours_moved_aside(self):
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        mine = {"reports/fx_cash.rpt": "my fx notes\n"}
        for rel, text in mine.items():
            _yours(root / rel, text)
        said = _run(self, root)
        self.assertFalse((root / "reports/fx_cash.rpt").exists())
        self.assertEqual((root / "work/kept/fx_cash.rpt").read_text(), "my fx notes\n")
        self.assertIn("moved reports/fx_cash.rpt (no record shows taxjson wrote it) to "
                      "work/kept/fx_cash.rpt, a report this run does not write", said)
        self.assertNotIn("removed reports/fx_cash.rpt", said)

    def test_a_summary_of_yours_moved_aside_then_written(self):
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        _yours(root / "reports/run_summary.json", '{"my": "summary"}\n')
        said = _run(self, root)
        self.assertEqual((root / "work/kept/run_summary.json").read_text(),
                         '{"my": "summary"}\n')
        self.assertIn("moved reports/run_summary.json (no record shows taxjson wrote it) "
                      "to work/kept/run_summary.json; this run writes its own", said)
        self.assertEqual(R.vouched(root / "reports/run_summary.json"), R.OK)

    def test_an_older_taxjsons_summary_replaced(self):
        """A work/ holding no note (an older taxjson's): its summary goes by
        its name, as that taxjson's runs did; nothing is moved aside."""
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        for rp in (root / "work/.deps").rglob("*.json"):
            if set(json.loads(rp.read_text())) <= {"format", R.PENDING}:
                rp.unlink()             # (a note alone: none in an older work/)
        said = _run(self, root)
        self.assertNotIn("run_summary.json", said)
        self.assertFalse((root / "work/kept").exists())
        self.assertEqual(R.vouched(root / "reports/run_summary.json"), R.OK)

    def test_a_summary_of_yours_before_any_run_moved_aside(self):
        """A project with no work/ (new, or after `tjs clean`): nothing says
        an older taxjson wrote the file, even one that reads as a run
        summary (another project's, kept here), so it is moved aside and
        said, never removed (TJ-6194)."""
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        self.assertFalse((root / "work").exists())
        kept = '{"schema_version": 1, "year": 2024, "no_purchase": []}\n'
        _yours(root / "reports/run_summary.json", kept)
        said = _run(self, root)
        self.assertEqual((root / "work/kept/run_summary.json").read_text(), kept)
        self.assertIn("moved reports/run_summary.json (no record shows taxjson wrote it) "
                      "to work/kept/run_summary.json; this run writes its own", said)
        self.assertEqual(R.vouched(root / "reports/run_summary.json"), R.OK)

    def test_a_file_of_yours_in_an_older_work_moved_aside(self):
        """An older taxjson's work/ (records, no note): only a file that
        reads as a run summary goes by its name (lib/first_run
        `reads_as_summary`); one of yours there is moved aside."""
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        _run(self, root)
        for rp in (root / "work/.deps").rglob("*.json"):
            if set(json.loads(rp.read_text())) <= {"format", R.PENDING}:
                rp.unlink()             # (a note alone: none in an older work/)
        _yours(root / "reports/run_summary.json", '{"my": "summary"}\n')
        said = _run(self, root)
        self.assertEqual((root / "work/kept/run_summary.json").read_text(),
                         '{"my": "summary"}\n')
        self.assertIn("moved reports/run_summary.json (no record shows taxjson wrote it) "
                      "to work/kept/run_summary.json; this run writes its own", said)

    def test_a_retired_watchlist_moved_aside(self):
        root = taxable_tt_project(Path(private_dir()) / "p", tt=_TRADES)
        plant(root / "reports/exports/zzqa_SA.csv", "ZZQA.TO\n")
        said = _run(self, root)
        self.assertFalse((root / "reports/exports").exists())
        self.assertEqual((root / "work/kept/zzqa_SA.csv").read_text(), "ZZQA.TO\n")
        self.assertIn("moved 1 old watchlist file(s) in reports/exports/", said)


class TestACryptoAccountsEvidence(unittest.TestCase):

    def test_moved_aside_with_its_exchanges_export_taken_out(self):
        """Two crypto accounts: the first pass parses each before any
        account's sends stage (pipeline/stages `stage_account`,
        `parse_only`)."""
        root = accounts_files_project(
            Path(private_dir()) / "p", year=2024,
            accounts={"crypto": "taxable", "wallet": "taxable"},
            settings='local_timezone = "America/Toronto"')
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text().replace(
            'type = "taxable"\n', 'type = "taxable"\ncrypto = true\n').replace(
            "source_currencies = []\n", ""))
        for name in ("kraken_demo.csv", "coinbase_demo.csv"):
            plant(root / "inputs/crypto" / name, (EXAMPLES / name).read_text())
        _run(self, root)
        ev = root / "work/crypto_kraken_transfers.json"
        self.assertTrue(ev.is_file())
        _yours(ev, '{"my": "wallet notes"}\n')
        os.unlink(root / "inputs/crypto/kraken_demo.csv")
        said = _run(self, root)
        self.assertFalse(ev.exists())
        self.assertEqual((root / "work/kept" / ev.name).read_text(), '{"my": "wallet notes"}\n')
        self.assertIn(f"moved work/{ev.name}", said)


if __name__ == "__main__":
    unittest.main()
