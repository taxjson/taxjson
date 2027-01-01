"""The one crypto account's own pass runs once the in-kind contributions are
marked in the registered accounts' book (backlog TJ-5442).

The pass ran in the account's stage, before the run marked a contribution's
plan acquisition in work/sheltered_base.json: its file was older than the
book, so after every clean run `tjs sum` and `tjs form-export` refused the
books as stale, and no run cleared it.

- After a clean full run, and after a second one, they answer; the pass's
  file is no older than the book.
- With no in-kind line, with a box 18 entry, and with two crypto accounts
  (one blended pass): the same.
- `tjs run --account` of any account stales the books as before, and a full
  run clears it.

All data synthetic."""
import json
import os
import unittest
from pathlib import Path

from _support.cli_command_runs import _tjs
from _support.transfer_in_kind import _ib, _project
from _tmpfiles import private_dir

ACCOUNTS = ('[accounts.cb]\ntype = "taxable"\ncrypto = true\n'
            '[accounts.margin]\ntype = "taxable"\n'
            '[accounts.tfsa]\ntype = "sheltered"\nplan = "tfsa"\ntransfers = true\n')
COINS = ("BUYSELL 2025-01-10 10:00:00 ZYQC 2 CAD 100 -200 0\n"
         "BUYSELL 2025-02-10 10:00:00 ZYQC -1 CAD 80 80 0\n")
FILES = {"inputs/margin/ib.csv": _ib([("2025-02-03", 100, 5)],
                                     [("2025-03-14", -100, 600)]),
         "inputs/margin/inkind.tt": "INKIND 2025-03-14 QZK.TO -100 CAD 6 plan=tfsa\n",
         "inputs/tfsa/t.tt": "BUYSELL 2025-02-05 10:00:00 ZYQD.TO 10 CAD 10 -100 0\n",
         "inputs/cb/c.tt": COINS}


class TestTheCryptoPassAfterTheMarking(unittest.TestCase):

    def _made(self, accounts=ACCOUNTS, **files) -> Path:
        texts = {**FILES, **{k.replace("__", "/") + ".tt": v for k, v in files.items()}}
        return _project(private_dir(), {k: v for k, v in texts.items() if v is not None},
                        accounts=accounts)

    def _run(self, root: Path, *args: str) -> None:
        r = _tjs(root, "run", "--no-input", *args)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])

    def _answers(self, root: Path) -> dict:
        r = _tjs(root, "sum", "--json")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-3000:])
        self.assertNotIn("stale", r.stderr)
        f = _tjs(root, "form-export")
        self.assertEqual(f.returncode, 0, (f.stdout + f.stderr)[-3000:])
        return json.loads(r.stdout)

    def _no_older(self, root: Path, name: str = "cb") -> None:
        book, wash = (os.stat(root / "work" / n).st_mtime_ns
                      for n in ("sheltered_base.json", f"{name}_gains_wash.json"))
        self.assertGreaterEqual(wash, book)

    def test_a_clean_run_is_followed_by_filing_commands_that_answer(self):
        root = self._made()
        for _ in (1, 2):
            self._run(root)
            self._answers(root)
            self._no_older(root)
        marked = json.loads((root / "work/sheltered_base.json").read_text())
        self.assertTrue([t for t in marked["transactions"] if t["symbol"] == "QZK.TO"])

    def test_no_in_kind_line(self):
        root = self._made(**{"inputs__margin__inkind": None})
        (root / "inputs/margin/ib.csv").write_text(_ib([("2025-02-03", 100, 5)]))
        self._run(root)
        self._answers(root)

    def test_a_box_18_split(self):
        root = self._made(inputs__tfsa__t="BUYSELL 2025-02-05 10:00:00 ZYQD.TO 10 CAD 10 -100 0\n",
                          inputs__margin__d="DIVIDEND 2025-03-10 10:00:00 QZK.TO 100 CAD 0.4 40\n")
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text() + '[[capital_gains_dividends]]\nsymbol = "QZK.TO"\n'
                                         'year = 2025\namount = 10.0\n')
        self._run(root)
        self._answers(root)
        self._no_older(root)
        self.assertTrue((root / "reports/cb_wash.sum").is_file())

    def test_two_crypto_accounts_blend_as_before(self):
        root = self._made(accounts=ACCOUNTS + '[accounts.kr]\ntype = "taxable"\ncrypto = true\n',
                          inputs__kr__k=COINS.replace("2025-01-10", "2025-01-11"))
        self._run(root)
        self._answers(root)
        for name in ("cb", "kr"):
            self._no_older(root, name)

    def test_an_account_run_then_a_full_one(self):
        for account in ("cb", "margin", "tfsa"):
            with self.subTest(account=account):
                root = self._made()
                self._run(root)
                wash = (root / "work/cb_gains_wash.json").read_bytes()
                self._run(root, "--account", account)
                self.assertEqual((root / "work/cb_gains_wash.json").read_bytes(), wash)
                self.assertEqual(_tjs(root, "sum", "--json").returncode, 1)
                self._run(root)
                self._answers(root)


if __name__ == "__main__":
    unittest.main()
