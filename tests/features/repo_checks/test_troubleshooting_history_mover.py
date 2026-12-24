"""scripts/troubleshooting_history.py (backlog TJ-5631): the entries of
docs/troubleshooting.md whose Fix starts with "upgrade" that the stable
release fixes move, byte for byte, into
docs/troubleshooting-history.md under their section's heading; each leaves
one line at the end of its section; the links to a heading that moved
follow it; the history page records the cut, which never moves back; a
second run changes nothing; an entry of the history fixed again in a newer
release stays there and is said; a page it does not know the shape of (an
entry with two Fixed in lines or a value past its line; a line whose entry
neither page holds, or lines and no history page) is refused with nothing
written; a file git does not track is never rewritten. Run with
`python3 -I` on a made-up repository
(tests/_support/suite_troubleshooting_pages.py).
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import _paths
from _support import suite_troubleshooting_pages as tsp

MOVER = _paths.REPO / "scripts" / "troubleshooting_history.py"
ALPHA = '"Error: alpha" on a made-up input'
EPSILON = '"Error: epsilon" twice'


def mover(root, *args):
    return subprocess.run([sys.executable, "-I", str(MOVER), "--root", str(root), *args],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)


class _Tree(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.addCleanup(self._td.cleanup)

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}


class TestTheMove(_Tree):
    def test_moves_what_stable_fixes_byte_for_byte_and_once(self):
        tsp.write_fixture(self.root, stable="v0.3.0")
        before = {e.title: e.text for e in tsp.all_entries(self.root)}
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "Info: moved 2 entries an upgrade fixes, fixed by v0.3.0 or earlier, to "
            "docs/troubleshooting-history.md; each leaves one line under \"Fixed in older "
            "releases\" in its section",
            "Info: docs/troubleshooting-history.md records the cut at v0.3.0 (was v0.2.0)",
            "Info: rewrote 2 links to a heading that moved: docs/commands.md 1, src/taxjson/msg.py 1"])
        main, hist = self.read(tsp.MAIN), self.read(tsp.HISTORY)
        # The main page: the rest of its text as it was, each section ending
        # with its lines; the history: each entry under its section, the new
        # ones after the old, a new section in the main page's order.
        self.assertEqual(main, tsp.FIXTURE_MAIN.replace(tsp.entry(ALPHA, "`v0.3.0`") + "\n", "")
                         .replace("(1)", "(2)").replace(
                             "troubleshooting-history.md\n\n## Crypto",
                             f"troubleshooting-history.md\n- {ALPHA} — fixed in v0.3.0: in "
                             "troubleshooting-history.md\n\n## Crypto")
                         .replace("\n" + tsp.entry(EPSILON, "`v0.3.0`"),
                                  f"\n#### Fixed in older releases (1)\n\n- {EPSILON} — fixed in "
                                  "v0.3.0: in troubleshooting-history.md\n"))
        self.assertEqual(hist, tsp.FIXTURE_HISTORY.replace("cut at: v0.2.0", "cut at: v0.3.0")
                         + "\n" + tsp.entry(ALPHA, "`v0.3.0`")
                         + "\n## Crypto\n\n" + tsp.entry(EPSILON, "`v0.3.0`"))
        after = {e.title: e.text for e in tsp.all_entries(self.root)}
        self.assertEqual({t: after[t].rstrip("\n") for t in after},
                         {t: before[t].rstrip("\n") for t in before})
        self.assertIn("[alpha](troubleshooting-history.md#error-alpha-on-a-made-up-input)",
                      self.read("docs/commands.md"))
        self.assertIn("[gamma](troubleshooting.md#error-gamma-from-a-setting) and "
                      "[the section](troubleshooting.md#crypto)", self.read("docs/commands.md"))
        self.assertEqual(self.read("src/taxjson/msg.py"), tsp.FIXTURE_SOURCE.replace(
            "troubleshooting.md#error-epsilon", "troubleshooting-history.md#error-epsilon"))
        # A second run, --check and --list: nothing to do, nothing written.
        files = self.files()
        r = mover(self.root)
        self.assertEqual((r.returncode, r.stdout), (0, "Info: nothing to move: no whole entry of "
                         "docs/troubleshooting.md is one an upgrade fixes, fixed by v0.3.0 or "
                         "earlier\n"), r.stderr)
        self.assertEqual(mover(self.root, "--check").returncode, 0)
        self.assertEqual(mover(self.root, "--list").stdout, "")
        self.assertEqual(self.files(), files)

    def test_check_and_list_say_what_a_run_would_change_and_change_nothing(self):
        tsp.write_fixture(self.root, stable="v0.3.0")
        files = self.files()
        r = mover(self.root, "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Error: a run would change docs/commands.md, docs/troubleshooting-history.md, "
                      "docs/troubleshooting.md, src/taxjson/msg.py (2 entries an upgrade fixes, "
                      "fixed by v0.3.0 or earlier, to move)", r.stderr)
        r = mover(self.root, "--list")
        self.assertEqual((r.returncode, r.stdout.split()), (0, [
            "docs/commands.md", "docs/troubleshooting-history.md", "docs/troubleshooting.md",
            "src/taxjson/msg.py"]))
        # --stable instead of channels.json's: what promote asks before it
        # writes the new channels.json.
        self.assertEqual(mover(self.root, "--stable", "v0.2.0", "--list").stdout, "")
        self.assertEqual(mover(self.root, "--stable", "v0.2.0", "--check").returncode, 0)
        self.assertEqual(self.files(), files)

    def test_stable_is_read_from_channels_json(self):
        tsp.write_fixture(self.root, stable="v0.4.0")
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("moved 3 entries an upgrade fixes, fixed by v0.4.0 or earlier,", r.stdout)
        tsp.write_fixture(self.root, stable=None)
        (self.root / "channels.json").unlink()
        files = self.files()
        for text, said in ((None, "channels.json: no \"stable\" release read (FileNotFoundError)"),
                           ('{"beta": "v0.4.0"}', "channels.json: \"stable\" is None, not a vX.Y.Z"),
                           ('{"stable": "0.4"}', "channels.json: \"stable\" is '0.4', not a vX.Y.Z")):
            if text is not None:
                (self.root / "channels.json").write_text(text)
                files["channels.json"] = text.encode()
            r = mover(self.root)
            self.assertEqual(r.returncode, 2)
            self.assertIn(f"Error: {said}", r.stderr)
            self.assertEqual(self.files(), files)
        self.assertIn("--stable 'v4': a release is vX.Y.Z", mover(self.root, "--stable", "v4").stderr)

    def test_the_first_run_writes_the_history_page(self):
        tsp.write_fixture(self.root, stable="v0.3.0")
        (self.root / tsp.HISTORY).unlink()
        main = self.read(tsp.MAIN)
        (self.root / tsp.MAIN).write_text(main[:main.index("\n#### Fixed")] + main[main.index(
            "\n## Crypto"):], encoding="utf-8")
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        hist = self.read(tsp.HISTORY)
        self.assertTrue(hist.startswith("# Troubleshooting: fixed in older releases\n\n"
                                        "<!-- cut at: v0.3.0 -->\n\nThe entries of"), hist)
        self.assertEqual([(e.section, e.title) for e in tsp.entries(hist)],
                         [("Setting up", ALPHA), ("Crypto", EPSILON)])
        self.assertEqual(mover(self.root, "--check").returncode, 0)

    def test_an_entry_whose_fix_is_a_users_step_stays_whole(self):
        # Only a Fix starting with "upgrade" moves: alpha, fixed in v0.3.0
        # like epsilon, has a Fix that does not, so it stays whole at any
        # cut; its links stay too.
        tsp.write_fixture(self.root, stable="v0.4.0")
        alpha = tsp.entry(ALPHA, "`v0.3.0`")
        own = alpha.replace("- **Fix:** upgrade.", "- **Fix:** add the line the message names.")
        (self.root / tsp.MAIN).write_text(self.read(tsp.MAIN).replace(alpha, own), encoding="utf-8")
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Info: moved 2 entries an upgrade fixes, fixed by v0.4.0 or earlier,", r.stdout)
        self.assertIn(own, self.read(tsp.MAIN))
        self.assertNotIn(ALPHA, self.read(tsp.HISTORY))
        self.assertIn('"Warning: beta" with a blank cell — fixed in v0.4.0', self.read(tsp.MAIN))
        self.assertIn("[alpha](troubleshooting.md#error-alpha-on-a-made-up-input)",
                      self.read("docs/commands.md"))
        self.assertEqual(mover(self.root, "--check").returncode, 0)
        self.assertEqual(mover(self.root, "--stable", "v9.0.0", "--list").stdout.split(),
                         [tsp.HISTORY], "a later cut moves nothing more but the cut line")

    def test_a_link_follows_its_heading_when_a_repeated_anchor_shifts(self):
        # Two titles one anchor: GitHub names the second "-1". The first
        # moves, and the second is the main page's "error-zeta" now.
        tsp.write_fixture(self.root, stable="v0.3.0")
        main = self.read(tsp.MAIN).replace("## Crypto\n\n", "## Crypto\n\n" + tsp.entry(
            '"Error: zeta"', "`v0.2.0`") + "\n" + tsp.entry("Error: zeta", "`v0.4.0`") + "\n")
        (self.root / tsp.MAIN).write_text(main, encoding="utf-8")
        (self.root / "README.md").write_text(
            "[a](docs/troubleshooting.md#error-zeta) [b](docs/troubleshooting.md#error-zeta-1)\n")
        self.assertEqual(mover(self.root).returncode, 0)
        self.assertEqual(self.read("README.md"), "[a](docs/troubleshooting-history.md#error-zeta) "
                                                 "[b](docs/troubleshooting.md#error-zeta)\n")

    def test_a_file_git_does_not_track_is_never_rewritten(self):
        # In a checkout, the files git tracks: release.sh's `git add` refuses
        # an ignored one (a build folder's copy), and an untracked one is no
        # part of the release. A tree that is no checkout (a `git archive`
        # copy) holds tracked files alone: every file counts there.
        tsp.write_fixture(self.root, stable="v0.3.0")
        link = "[alpha](docs/troubleshooting.md#error-alpha-on-a-made-up-input)\n"
        (self.root / ".gitignore").write_text("build/\n")
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        ignored = self.root / "packages" / "taxjson-fetch" / "build" / "lib" / "m.py"
        ignored.parent.mkdir(parents=True)
        ignored.write_text(f"TEXT = {link!r}\n")
        (self.root / "NOTES.md").write_text(link)
        files = {"docs/commands.md", tsp.HISTORY, tsp.MAIN, "src/taxjson/msg.py"}
        self.assertEqual(set(mover(self.root, "--list").stdout.split()), files)
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Info: rewrote 2 links to a heading that moved: docs/commands.md 1, "
                      "src/taxjson/msg.py 1", r.stdout)
        self.assertEqual(ignored.read_text(), f"TEXT = {link!r}\n")
        self.assertEqual(self.read("NOTES.md"), link)
        self.assertIn("(troubleshooting-history.md#error-alpha", self.read("docs/commands.md"))
        # A .git it cannot read is refused, nothing written.
        tsp.write_fixture(self.root, stable="v0.3.0")
        shutil.rmtree(self.root / ".git")
        (self.root / ".git").write_text("not a git file\n")
        files = self.files()
        r = mover(self.root)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"Error: git ls-files failed in {self.root.resolve()} (", r.stderr)
        self.assertEqual(self.files(), files)


class TestFixedAgainAndRefusals(_Tree):
    def test_an_entry_fixed_again_after_it_moved_stays_in_the_history(self):
        tsp.write_fixture(self.root, stable="v0.2.0")
        hist = self.read(tsp.HISTORY).replace("`v0.1.0`", "`v0.4.0`")
        (self.root / tsp.HISTORY).write_text(hist, encoding="utf-8")
        r = mover(self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Info: ""Error: old" in a release before": fixed in v0.4.0, newer than the cut '
                      'v0.2.0: its whole entry stays in docs/troubleshooting-history.md', r.stdout)
        self.assertEqual(self.read(tsp.HISTORY), hist)
        # Its line names the release that fixed it last.
        self.assertIn('- "Error: old" in a release before — fixed in v0.4.0: in '
                      'troubleshooting-history.md\n', self.read(tsp.MAIN))
        self.assertEqual(mover(self.root, "--check").returncode, 0)

    def test_a_page_of_another_shape_is_refused_and_nothing_is_written(self):
        old = tsp.entry('"Error: old" in a release before', "`v0.1.0`")
        cases = (
            (tsp.HISTORY, old, tsp.entry('"Error: old" in a release before', "unreleased"),
             'Fixed in is unreleased, not a release: an entry fixed again after it moved goes back '
             'whole to docs/troubleshooting.md'),
            (tsp.HISTORY, "## Setting up", "## Set-up",
             'the section "Set-up" is no section of docs/troubleshooting.md'),
            (tsp.MAIN, "## Crypto\n\n", "## Crypto\n\n" + old + "\n",
             '""Error: old" in a release before" is the title of a whole entry in '
             'docs/troubleshooting.md and of one in docs/troubleshooting-history.md'),
            (tsp.MAIN, "## Crypto\n\n", "## Crypto\n\n##### A note\n\n",
             "docs/troubleshooting.md:34: a heading this page has no place for: ##### A note"),
            (tsp.MAIN, "before — fixed in v0.1.0:", "before (fixed in v0.1.0):",
             'docs/troubleshooting.md:30: a line under "#### Fixed in older releases (N)" that is '
             'no pointer line'),
            (tsp.HISTORY, "<!-- cut at: v0.2.0 -->", "<!-- cut at: 0.2 -->",
             "docs/troubleshooting-history.md: '<!-- cut at: 0.2 -->' is no cut line: write it "
             "<!-- cut at: vX.Y.Z -->"),
            (tsp.HISTORY, "<!-- cut at: v0.2.0 -->", "<!-- cut at: v0.2.0 -->\n<!-- cut at: v0.1.0 -->",
             "docs/troubleshooting-history.md: 2 cut lines: keep the one naming the newest release"),
            # The move reads one Fixed in line: a second, or a value past it,
            # could hold a newer release.
            (tsp.MAIN, "- **Fixed in:** —\n", "- **Fixed in:** —\n- **Fixed in:** `v0.1.0`\n",
             'docs/troubleshooting.md:26: ""Error: gamma" from a setting": a second Fixed in line: '
             'keep one, naming each release that fixed it'),
            (tsp.HISTORY, "- **Fixed in:** `v0.1.0`\n",
             "- **Fixed in:** `v0.1.0`\n- **Fixed in:** `v0.1.0`\n",
             'docs/troubleshooting-history.md:14: ""Error: old" in a release before": a second '
             'Fixed in line'),
            (tsp.MAIN, "- **Fixed in:** `v0.4.0`\n",
             "- **Fixed in:** `v0.1.0` for one part;\n  the rest in `v0.4.0`\n",
             'docs/troubleshooting.md:19: ""Warning: beta" with a blank cell": its Fixed in value '
             'goes on past its line: write it on the one line'),
            # An entry whose Fix does not start with "upgrade" stays whole
            # in the main page: one in the history page goes back.
            (tsp.HISTORY, "- **Fix:** upgrade.\n", "- **Fix:** add the line it names.\n",
             'docs/troubleshooting-history.md:9: ""Error: old" in a release before": its Fix does '
             'not start with "upgrade": such an entry goes back whole to docs/troubleshooting.md'),
            # A line whose entry is in neither page: the lines are written
            # from the history page's entries, so a run would drop it.
            (tsp.HISTORY, '### "Error: old"', '### "Error: older"',
             'docs/troubleshooting.md:30: ""Error: old" in a release before" is the title of no '
             'entry in either file (1 such line(s)): put its entry back in '
             'docs/troubleshooting-history.md from git, or delete the line if it goes for good'),
        )
        for rel, old_text, new_text, said in cases:
            with self.subTest(said=said[:40]):
                tsp.write_fixture(self.root, stable="v0.3.0")
                text = self.read(rel)
                self.assertIn(old_text, text)
                (self.root / rel).write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
                files = self.files()
                r = mover(self.root)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(said, r.stderr)
                self.assertEqual(self.files(), files)
                self.assertEqual(mover(self.root, "--check").returncode, 2)


class TestNoHistoryPage(_Tree):
    def test_lines_with_no_history_page_are_refused(self):
        # A run would write the lines from no entries: every line would go.
        tsp.write_fixture(self.root, stable="v0.3.0")
        (self.root / tsp.HISTORY).unlink()
        files = self.files()
        for args in ((), ("--check",), ("--list",)):
            with self.subTest(args=args):
                r = mover(self.root, *args)
                self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                self.assertEqual(r.stderr, "Error: docs/troubleshooting-history.md is missing, and "
                                 "docs/troubleshooting.md:28 has lines under \"Fixed in older "
                                 "releases\" for the entries it held: restore it from git; a run "
                                 "without it would drop every line\n")
        self.assertEqual(self.files(), files)


class TestTheCut(_Tree):
    """The history page records the stable release it was cut at; the cut
    moves forward with stable, alone when nothing is due, and never back."""

    def moved_at_v0_3_0(self):
        tsp.write_fixture(self.root, stable="v0.3.0")
        self.assertEqual(mover(self.root).returncode, 0)
        return self.read(tsp.HISTORY)

    def stable(self, release):
        (self.root / "channels.json").write_text(json.dumps({"stable": release, "beta": release}))

    def test_the_cut_moves_forward_alone_when_nothing_is_due(self):
        hist = self.moved_at_v0_3_0()
        self.stable("v0.3.1")
        self.assertEqual(mover(self.root, "--list").stdout, tsp.HISTORY + "\n")
        self.assertEqual(mover(self.root, "--check").returncode, 1)
        r = mover(self.root)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (0, [
            "Info: nothing to move: no whole entry of docs/troubleshooting.md is one an upgrade "
            "fixes, fixed by v0.3.1 or earlier",
            "Info: docs/troubleshooting-history.md records the cut at v0.3.1 (was v0.3.0)"]), r.stderr)
        self.assertEqual(self.read(tsp.HISTORY), hist.replace("cut at: v0.3.0", "cut at: v0.3.1"))

    def test_the_cut_never_moves_back(self):
        self.moved_at_v0_3_0()
        self.stable("v0.2.0")
        files = self.files()
        back = ("Info: stable v0.2.0 is older than the cut v0.3.0 recorded in "
                "docs/troubleshooting-history.md: the cut never moves back, so it stays at v0.3.0")
        r = mover(self.root)
        self.assertEqual((r.returncode, r.stdout.splitlines()), (0, [
            "Info: nothing to move: no whole entry of docs/troubleshooting.md is one an upgrade "
            "fixes, fixed by v0.3.0 or earlier", back]), r.stderr)
        r = mover(self.root, "--check")
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1]), (0, back))
        self.assertEqual(mover(self.root, "--stable", "v0.1.0", "--list").stdout, "")
        self.assertEqual(self.files(), files)

    def test_a_history_page_without_a_cut_line_gets_one(self):
        tsp.write_fixture(self.root, stable="v0.2.0")
        hist = self.read(tsp.HISTORY)
        (self.root / tsp.HISTORY).write_text(hist.replace("<!-- cut at: v0.2.0 -->\n\n", ""),
                                             encoding="utf-8")
        r = mover(self.root)
        self.assertIn("Info: docs/troubleshooting-history.md records the cut at v0.2.0 (none recorded "
                      "before)", r.stdout)
        self.assertEqual(self.read(tsp.HISTORY), hist)


class TestTheRepositorysPages(unittest.TestCase):
    def test_this_tree_has_nothing_to_move_at_its_cut(self):
        # At the cut the page records: channels.json's stable may have moved
        # since (a promote), and the next prepare moves what it fixes.
        cut = tsp.cut(_paths.REPO)
        self.assertIsNotNone(cut)
        stable = "v%d.%d.%d" % cut
        r = mover(_paths.REPO, "--check", "--stable", stable)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"fixed by {stable} or earlier", r.stdout)


if __name__ == "__main__":
    unittest.main()
