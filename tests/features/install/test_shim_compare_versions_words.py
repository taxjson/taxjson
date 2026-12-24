"""A copy's shim and `compare-versions` (backlog TJ-5612): the shim hands
a line to the manager only when it is the comparison alone, and its
refusal says what it saw (an unknown or abbreviated option, a word that
is no version, a third version, a word after the two, a `--`), never
"must run alone" for a mistyped word. Its list of the command's options
is the parser's. Its text is the one the live check's SHIM_RECORD has
for its number (backlog TJ-5635).

A copy here is a folder holding the pinned marker and the installer's
shim in bin/ (install.sh `shim_text`), in a versions folder whose manager
is a stand-in that records what it was handed. Nothing is installed and
nothing reaches the network; the shim runs under each POSIX shell found
(sh, and bash: macOS's /bin/sh)."""

import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support.release_versions import REPO, SHIM
from taxjson.cli.parser import _build_parser
from taxjson.lib import channels as ch
from taxjson.lib import versions as vs

SHELLS = [s for s in (shutil.which("sh"), shutil.which("bash")) if s]


def _shim_options():
    """The shim's list of compare-versions' options (its `cv_opts`)."""
    m = re.search(r"^ *cv_opts='([^']*)'$", SHIM, re.M)
    assert m, "no cv_opts line in the shim"
    return m.group(1).split()


class TestTheShimsListIsTheParsers(unittest.TestCase):
    def test_the_options_are_the_parsers(self):
        _p, sub = _build_parser()
        parser = {o for a in sub.choices["compare-versions"]._actions
                  for o in a.option_strings}
        mine = _shim_options()
        self.assertEqual(len(mine), len(set(mine)), mine)
        self.assertEqual(set(mine), parser)
        # Spelled in full there too: the shim refuses an abbreviation.
        self.assertFalse(sub.choices["compare-versions"].allow_abbrev)

    def test_the_shims_number_is_the_installers(self):
        # A changed shim is written into every installed copy only when
        # its number moves (install.sh `reshim_all`).
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        api = re.search(r"^SHIM_API=(\d+)$", text, re.M).group(1)
        self.assertIn(f"\n# shim-api: {api}\n", SHIM)


class TestTheShimsTextIsItsNumbers(unittest.TestCase):
    def test_the_shims_text_is_the_one_recorded_for_its_number(self):
        # So a number names one text for good (backlog TJ-5635): the
        # live check's SHIM_RECORD, one sha256 per SHIM_API, never
        # edited; its step "the shim text and its number" holds every
        # release with a number to the same text.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        api = int(re.search(r"^SHIM_API=(\d+)$", text, re.M).group(1))
        check = (REPO / "scripts" / "live_install_check.sh").read_text(encoding="utf-8")
        block = re.search(r'^SHIM_RECORD="\n(.*?)^"$', check, re.M | re.S)
        self.assertIsNotNone(block, "no SHIM_RECORD in scripts/live_install_check.sh")
        lines = [line.split() for line in block.group(1).splitlines()]
        for line in lines:
            self.assertRegex(" ".join(line), r"^\d+ [0-9a-f]{64}$")
        numbers = [int(n) for n, _h in lines]
        self.assertEqual(numbers, sorted(set(numbers)), "one line per number, in order")
        h = hashlib.sha256(SHIM.encode("utf-8")).hexdigest()
        self.assertEqual(
            dict((int(n), sha) for n, sha in lines).get(api), h,
            f"install.sh's shim text (sha256 {h}) is not the one SHIM_RECORD "
            f"(scripts/live_install_check.sh) has for its SHIM_API, {api}: a "
            f"changed shim takes the next SHIM_API and a line of its own there "
            f"('{max(numbers) + 1} {h}'); a line is never edited")


@unittest.skipUnless(SHELLS, "no POSIX shell")
class TestTheShimsComparison(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = Path(td.name)
        copy = self.d / "versions" / "v1.0.0"
        (copy / "bin").mkdir(parents=True)
        (copy / ch.PINNED_MARKER).write_text("v1.0.0\n")
        self.shim = copy / "bin" / "tjs"
        self.shim.write_text(SHIM)
        self.shim.chmod(0o755)
        self.log = self.d / "handed.log"
        manager = self.d / "manager" / "tjs"
        manager.parent.mkdir()
        manager.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{self.log}"\n')
        manager.chmod(0o755)
        (self.d / "versions" / vs.MANAGER_PTR).write_text(f"{manager}\n")

    def shim_run(self, shell, *argv):
        return subprocess.run(
            [shell, str(self.shim), *argv], capture_output=True, text=True,
            cwd=self.d, stdin=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.d / "home"),
                 "LANG": "C.UTF-8"})

    def handed(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_the_comparison_alone_reaches_the_manager(self):
        lines = [("compare-versions", "v1.0.0", "default"),
                 ("-C", "proj", "compare-versions", "dev", "1.2.0", "--json"),
                 ("compare-versions", *_shim_options(), "v1.0.0", "default")]
        for shell in SHELLS:
            for argv in lines:
                with self.subTest(shell=shell, argv=argv):
                    self.log.unlink(missing_ok=True)
                    r = self.shim_run(shell, *argv)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(self.handed(), [" ".join(argv)])

    def test_a_refusal_says_what_it_saw(self):
        opts = "Its options, spelled in full: --json --details --keep -h --help."
        alone = ("Run it alone on its command line: two versions and its "
                 "options (--json --details --keep -h --help).")
        cases = (
            # a mistyped option
            (("v1.0.0", "default", "--jsn"),
             "compare-versions has no option --jsn", opts),
            # an abbreviated one (the parser takes none)
            (("--det", "v1.0.0", "default"),
             "compare-versions has no option --det (--det is short for "
             "--details: spell it in full)", opts),
            (("v1.0.0", "default", "--json=1"),
             'compare-versions has no option "--json=1"', opts),
            # a word that is no version
            (("stable", "v1.0.0"),
             'compare-versions compares two versions, and "stable" is not one',
             "A and B: an installed release vX.Y.Z (tjs versions lists them), "
             "dev or default."),
            (("v1.0.0", ""),
             'compare-versions compares two versions, and "" is not one', "A and B"),
            # more than the comparison: these are the ones not alone
            (("v1.0.0", "v1.1.0", "sum"),
             'compare-versions must run alone: "sum" follows its two versions',
             alone),
            (("v1.0.0", "v1.1.0", "v1.2.0"),
             "compare-versions must run alone: v1.2.0 is a third version "
             "after its two", alone),
            (("v1.0.0", "default", "--", "sum"),
             "compare-versions must run alone: -- after it starts another "
             "command", alone),
        )
        for shell in SHELLS:
            for tail, said, hint in cases:
                with self.subTest(shell=shell, tail=tail):
                    r = self.shim_run(shell, "compare-versions", *tail)
                    self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                    lines = r.stderr.splitlines()
                    self.assertEqual(lines[0], f"tjs: error: {said}")
                    self.assertTrue(lines[1].startswith(f"  {hint}"), lines)
                    self.assertEqual(lines[2:], ["  Nothing was run."])
                    if "must run alone" not in said:
                        self.assertNotIn("must run alone", r.stderr)
                    self.assertEqual(self.handed(), [])


if __name__ == "__main__":
    unittest.main()
