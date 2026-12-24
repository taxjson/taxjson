"""`tjs init` writes the crypto account commented out (backlog TJ-6230, the
owner's decision of 2026-12-22): a fresh project files once its taxable
accounts have their exports, and the refusal of a taxable account with no
activity input stays (TJ-6002).

- A fresh project (Canada or the US, one folder or the years): its accounts
  are the scaffold's three, no live `[accounts.crypto]` and no
  inputs/crypto/; the three commented lines of the crypto account follow
  the note on more accounts, with what to do.
- With one taxable export, `tjs run` then `tjs sum` exits 0 (it refused,
  naming `[accounts.crypto]`, before).
- The three lines uncommented: a crypto account, which `tjs format --write`
  lays out with the others (the note says so), the account as it was.
- The next steps ask for `local_timezone` (a machine whose zone cannot be
  read) for a crypto account only, as docs/getting-started.md does.
- The demo ships exchange exports: its crypto account stays live.

All data synthetic."""
import re
import tomllib
import unittest
from pathlib import Path

import _paths
from _support.cli_init_projects import _tjs, init_project
from _tmpfiles import private_dir

from taxjson.lib.config_template import CRYPTO_EXAMPLE

EXAMPLES = _paths.REPO / "examples"


def _config(root: Path) -> Path:
    return root / "taxjson.toml" if (root / "taxjson.toml").is_file() \
        else root / "2025" / "taxjson.toml"


class TestAFreshProject(unittest.TestCase):

    def test_no_live_crypto_account(self):
        for args, accounts in (
                (("--single", "--country", "canada"), ["margin", "rrsp", "tfsa"]),
                (("--country", "canada"), ["margin", "rrsp", "tfsa"]),
                (("--single", "--country", "usa"), ["401k", "margin", "roth"])):
            with self.subTest(args=args):
                root = init_project(private_dir(), *args, "--year", "2025")
                text = _config(root).read_text(encoding="utf-8")
                cfg = tomllib.loads(text)
                self.assertEqual(sorted(cfg["accounts"]), accounts)
                self.assertFalse((root / "inputs" / "crypto").exists())
                self.assertEqual(sorted(p.name for p in (root / "inputs").iterdir()
                                        if p.is_dir() and p.name != "slips"), accounts)
                # The three lines, together, after the note on more accounts.
                block = "\n".join(CRYPTO_EXAMPLE)
                self.assertIn("\n" + block + "\n", text)
                self.assertLess(text.index("More accounts:"), text.index(block))
                note = " ".join(text[text.index("More accounts:"):text.index(block)]
                                .replace("## ", " ").split())
                self.assertIn("A Coinbase or Kraken account: delete the `# ` of the "
                              "three lines below (`tjs format --write` then lays them out "
                              "with the others) and save its exports in inputs/crypto/.",
                              note)

    def test_one_taxable_export_files(self):
        """The symptom: with margin's export alone, every filing command
        refused for the crypto account until its table was deleted."""
        root = init_project(private_dir(), "--single", "--country", "canada",
                            "--year", "2025")
        (root / "inputs" / "margin" / "questrade.csv").write_bytes(
            (EXAMPLES / "questrade_demo.csv").read_bytes())
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        r = _tjs(root, "sum")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("accounts.crypto", r.stdout + r.stderr)

    def test_the_lines_uncommented_make_the_account(self):
        root = init_project(private_dir(), "--single", "--country", "canada",
                            "--year", "2025")
        cfg = root / "taxjson.toml"
        text = cfg.read_text(encoding="utf-8")
        for line in CRYPTO_EXAMPLE:
            text = text.replace(line, line[len("# "):], 1)
        cfg.write_text(text, encoding="utf-8")
        self.assertEqual(tomllib.loads(text)["accounts"]["crypto"],
                         {"type": "taxable", "crypto": True})
        r = _tjs(root, "format", "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        laid = cfg.read_text(encoding="utf-8")
        self.assertEqual(tomllib.loads(laid)["accounts"], tomllib.loads(text)["accounts"])
        self.assertNotIn("# [accounts.crypto]", laid)
        r = _tjs(root, "format", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


_ORDER = ("margin", "tfsa", "rrsp", "roth", "401k", "crypto")   # (the page's order)


class TestTheCommandsPage(unittest.TestCase):

    def test_it_names_the_folders_init_makes(self):
        # docs/commands.md's `tjs init` tree: each country's account
        # folders, as `tjs init` makes them (no crypto/ since TJ-6230).
        text = (_paths.REPO / "docs" / "commands.md").read_text(encoding="utf-8")
        i = text.index("  inputs/<account>/")
        tree = " ".join(text[i:text.index("  holdings/", i)].split())
        for country in ("canada", "usa"):
            with self.subTest(country=country):
                root = init_project(private_dir(), "--single", "--country", country,
                                    "--year", "2025")
                dirs = [p.name for p in (root / "inputs").iterdir()
                        if p.is_dir() and p.name != "slips"]
                made = " ".join(f"{n}/" for n in sorted(dirs, key=_ORDER.index))
                self.assertRegex(tree, rf"{country}: {re.escape(made)}(,|$)")


class TestTheNextSteps(unittest.TestCase):

    def test_the_zone_is_asked_for_a_crypto_account(self):
        """On a machine whose zone cannot be read (or is UTC), the next
        steps ask for `local_timezone` for a crypto account only, as
        docs/getting-started.md does: the project has none until its
        lines are uncommented."""
        import argparse
        import contextlib
        import io
        from unittest import mock
        from taxjson.cli.setup import cmd_init
        for details, said in ((False, "and, for a crypto account, [settings] local_timezone."),
                              (True, "and, if you keep a crypto account, [settings] "
                                     "local_timezone (your IANA zone")):
            with self.subTest(details=details):
                root = Path(private_dir()) / "proj"
                out = io.StringIO()
                with contextlib.redirect_stdout(out), \
                        mock.patch("taxjson.lib.timezones.system_timezone", return_value=None):
                    cmd_init(argparse.Namespace(path=str(root), dir=".", force=False,
                                                country="canada", year=2025, single=True,
                                                details=details))
                self.assertIn(said, " ".join(out.getvalue().split()))
                self.assertNotIn("crypto", tomllib.loads(
                    (root / "taxjson.toml").read_text(encoding="utf-8"))["accounts"])


class TestTheDemo(unittest.TestCase):

    def test_its_crypto_account_stays_live(self):
        """The demo ships Coinbase and Kraken exports in inputs/crypto/."""
        root = init_project(private_dir(), "--demo")
        cfg = tomllib.loads((root / "2024" / "taxjson.toml").read_text(encoding="utf-8"))
        self.assertIs(cfg["accounts"]["crypto"].get("crypto"), True)
        self.assertTrue(sorted((root / "inputs" / "crypto").glob("*.csv")))


if __name__ == "__main__":
    unittest.main()
