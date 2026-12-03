"""An install of the layout before the copies is converted by an upgrade,
and its folder is never removed by it.

That layout was one checkout with its venv in ~/.local/share/taxjson and
links to it in ~/.local/bin. The installer builds its release as a copy
(never an older one), makes the copy the default and puts the launchers
in the links' place. The folder itself is left exactly as it was,
whatever it holds: removing it is the user's own act (`tjs uninstall
--older-install`, tests/features/install/test_older_install_removal.py).
Local made-up repositories and python stand-ins only.
"""
import os
import subprocess

from _support.release_upgrades import _Upgrades, snapshot
from taxjson.lib import older_install as oi
from taxjson.lib import versions as vs
from taxjson.lib import channels as ch

REMOVE = "tjs uninstall --older-install"


class TestConversion(_Upgrades):

    def left(self, r, old=None):
        """The closing lines say the folder is left, where it is, and
        that `tjs` no longer runs it."""
        old = old or self.old
        self.assertIn("The older install is left where it is, untouched",
                      r.stdout)
        self.assertIn(f"     {old}\n", r.stdout)
        self.assertIn("`tjs` no longer runs it, and it is not needed any "
                      "more.", r.stdout)

    def test_the_older_install_is_converted_and_its_folder_left(self):
        old = self.old_layout("v0.2.0")
        self.assertEqual(self.runs("tjs", "x"), "older install v0.2.0: x")
        before = snapshot(old)
        r = self.upgrade(ok=True)
        # The same release, as a copy, the default; launchers where the
        # links were; the older folder byte for byte as it was.
        self.assertEqual(self.default_is(), "v0.2.0")
        for name in ("tjs", "taxjson"):
            self.assertFalse((self.launchers / name).is_symlink())
            self.assertEqual(self.runs(name, "x"), "copy v0.2.0: x")
        self.assertEqual(snapshot(old), before)
        self.assertEqual(self.remembered(), "stable")
        said = r.stdout
        self.assertIn("an install of the layout before the copies is here "
                      f"(v0.2.0):\n     {self.old}\n", said)
        self.assertIn("The folder itself is left, untouched.", said)
        self.assertIn("default: v0.2.0  (was v0.2.0, the older install; "
                      "channel stable)", said)
        self.left(r)
        self.assertNotIn("removed", said)
        # Nothing of a removal is made beside it either.
        self.assertEqual(sorted(os.listdir(old.parent)),
                         ["taxjson", "taxjson-versions"])
        # Again: an ordinary upgrade with nothing to do; the folder is
        # still said, with the way to remove it.
        r = self.upgrade(ok=True)
        self.assertIn("nothing to upgrade", r.stdout)
        self.left(r)
        self.assertEqual(snapshot(old), before)

    def test_the_line_that_removes_it_is_named_where_a_tjs_has_it(self):
        # No release of this repository has the command: said so.
        self.old_layout("v0.2.0")
        r = self.upgrade(ok=True)
        self.assertIn("no tjs here has the command for it yet", r.stdout)
        self.assertNotIn(f"     {REMOVE}", r.stdout)
        # A release that has it: the line is named.
        self.real_release("v0.5.0")
        r = self.upgrade(ok=True)
        self.assertIn(f"     {REMOVE}\n     (it checks that the folder is an "
                      "install of taxjson, shows what is in it, then asks)",
                      r.stdout)

    def test_it_goes_forwards_with_the_channel_never_backwards(self):
        self.old_layout("v0.1.0")
        r = self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertIn("default: v0.2.0  (was v0.1.0, the older install; "
                      "channel stable)", r.stdout)
        self.assertIn("v0.1.0 is not installed as a copy.  Back: tjs install "
                      "v0.1.0, then tjs default v0.1.0", r.stdout)
        # Ahead of its channel: its own release is the copy.
        self.tearDown()
        self.setUp()
        self.old_layout("v0.3.0")
        r = self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertIn("on v0.3.0, newer than stable (v0.2.0) — staying",
                      r.stdout)
        self.assertFalse((self.versions / "v0.2.0").exists())
        # A version named goes back from it.
        self.tearDown()
        self.setUp()
        self.old_layout("v0.3.0")
        self.upgrade("--version", "v0.1.0", ok=True)
        self.assertEqual(self.default_is(), "v0.1.0")

    def test_an_older_install_ahead_of_a_release_is_not_taken_backwards(self):
        # v0.3.0 and one commit of the user's; stable is v0.2.0: the copy
        # is v0.3.0, said as what it was.
        old = self.old_layout("v0.3.0")
        (old / "f.txt").write_text("my work\n")
        self.git(old, "commit", "-q", "-am", "my work")
        before = snapshot(old)
        r = self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertIn("is here (v0.3.0+1 commits):", r.stdout)
        self.assertIn("on v0.3.0+1 commits, newer than stable (v0.2.0) — "
                      "staying on v0.3.0", r.stdout)
        self.assertIn("default: v0.3.0  (was v0.3.0+1 commits, the older "
                      "install; channel stable)", r.stdout)
        self.assertNotIn("Next: make the folder for your taxes", r.stdout)
        self.assertEqual(snapshot(old), before)

    def test_the_channel_it_remembered_is_converted_and_said_first(self):
        # dev: the checkout is on main: latest from now on.
        old = self.old_layout("v0.3.0", channel="dev")
        self.git(old, "checkout", "-q", "main")
        r = self.upgrade(ok=True)
        self.assertLess(r.stdout.index("was dev (the main branch"),
                        r.stdout.index("Prerequisites"))
        self.assertEqual(self.remembered(), "latest")
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertIn("default: v0.3.0  (was v0.3.0+1 commits, the older "
                      "install; channel latest)", r.stdout)
        self.assertNotIn("Next: make the folder for your taxes", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.3.0: x")
        # A pin: stable from now on; this run goes to the stable release
        # when it is newer than the pinned one.
        self.tearDown()
        self.setUp()
        self.old_layout("v0.1.0", channel="v0.1.0")
        r = self.upgrade(ok=True)
        self.assertLess(r.stdout.index("was a pinned version (v0.1.0)"),
                        r.stdout.index("Prerequisites"))
        self.assertEqual(self.remembered(), "stable")
        self.assertEqual(self.default_is(), "v0.2.0")

    def test_a_dry_run_says_it_would_be_left(self):
        old = self.old_layout("v0.1.0")
        (old / "notes.txt").write_text("mine\n")
        before = snapshot(self.home)
        r = self.upgrade(TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the default would become v0.2.0 (it is v0.1.0, the "
                      "older install)", r.stdout)
        self.assertIn("the older install would be left where it is, "
                      f"untouched (its links replaced by the launchers):\n"
                      f"     {old}\n", r.stdout)
        self.assertEqual(snapshot(self.home), before)

    def test_another_programs_tjs_is_left_with_a_note(self):
        self.old_layout("v0.2.0", links=False)
        self.launchers.mkdir(parents=True)
        theirs = self.launchers / "tjs"
        theirs.write_text("#!/bin/sh\necho somebody else\n")
        theirs.chmod(0o755)
        other = self.d / "other-taxjson"
        other.write_text("#!/bin/sh\necho another\n")
        other.chmod(0o755)
        (self.launchers / "taxjson").symlink_to(other)
        r = self.upgrade(ok=True)
        self.assertEqual(theirs.read_text(), "#!/bin/sh\necho somebody else\n")
        self.assertEqual(os.readlink(self.launchers / "taxjson"), str(other))
        self.assertEqual(self.default_is(), "v0.2.0")
        for name in ("tjs", "taxjson"):
            self.assertIn(f"NOTE: {self.launchers / name}\n         is not "
                          "taxjson's", r.stdout)
            self.assertIn(f"         {self.versions}/v0.2.0/bin/{name}\n",
                          r.stdout)
        self.assertIn(f"         It leads to: {other}\n", r.stdout)
        # Put elsewhere, the launchers are written, and remembered there.
        mine = self.d / "mybin"
        self.upgrade(ok=True, TAXJSON_BIN=str(mine))
        self.assertIn(vs.LAUNCH_SIGN, (mine / "tjs").read_text())
        self.assertEqual((self.versions / vs.LAUNCHERS_FILE).read_text(),
                         f"{mine}\n")

    def test_a_copy_named_by_taxjson_dir_is_no_older_install(self):
        self.upgrade(ok=True)
        copy = self.versions / "v0.2.0"
        before = snapshot(copy)
        r = self.upgrade(ok=True, TAXJSON_DIR=str(copy))
        self.assertNotIn("The older install is", r.stdout)
        self.assertNotIn("layout before the copies", r.stdout)
        self.assertEqual(snapshot(copy), before)
        self.assertEqual((copy / ch.PINNED_MARKER).read_text(), "v0.2.0\n")
        # (and what the variable is for now is said)
        self.assertIn("TAXJSON_DIR only names where an older install is "
                      "looked for now", r.stdout)

    def test_a_folder_named_by_taxjson_dir_is_converted_and_left(self):
        there = self.old_layout("v0.2.0", where=self.d / "elsewhere")
        before = snapshot(there)
        # Not told of it: its links are another program's to this run,
        # left; the text names the folder whole, says what it looks
        # like and how to tell the run; the closing block is not a new
        # install's.
        r = self.upgrade(ok=True)
        self.assertTrue((self.launchers / "tjs").is_symlink())
        self.assertIn(f"It leads to: {there}/venv/bin/tjs\n", r.stdout)
        self.assertIn("If that is an older install of taxjson that this run "
                      f"was not told about, tell it where:\n     "
                      f"TAXJSON_DIR={there}\n", r.stdout)
        self.assertNotIn("Next: make the folder for your taxes", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "older install v0.2.0: x")
        # Told: converted (the links replaced, said), the folder left.
        r = self.upgrade(ok=True, TAXJSON_DIR=str(there))
        self.assertIn("the older install's link is replaced by the launcher: "
                      f"{self.launchers / 'tjs'}", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")
        self.assertEqual(snapshot(there), before)

    def test_a_relative_taxjson_dir_is_refused(self):
        self.old_layout("v0.2.0")
        r = self.upgrade(TAXJSON_DIR="rel/taxjson")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("TAXJSON_DIR=rel/taxjson is not an absolute path",
                      r.stderr)
        self.assertFalse(self.versions.exists())
        self.assertTrue((self.launchers / "tjs").is_symlink())

    def test_a_folder_whose_repository_is_not_its_own_or_is_gone(self):
        """No .git at all, and a damaged .git inside a home folder that
        is itself a repository (git, left to itself, would answer for
        that one): the release it is on is not known; no channel is
        followed on a guess. A release named is the way on."""
        import shutil
        for case in ("no .git", "damaged, the home folder a repository"):
            with self.subTest(case=case):
                self.tearDown()
                self.setUp()
                old = self.old_layout("v0.3.0", channel="stable")
                if case == "no .git":
                    shutil.rmtree(old / ".git")
                else:
                    (old / ".git" / "HEAD").unlink()
                    self.git(self.home, "init", "-q", "-b", "main")
                    (self.home / "dotfile").write_text("mine\n")
                    self.git(self.home, "add", "dotfile")
                    self.git(self.home, "commit", "-q", "-m", "dotfiles")
                before = snapshot(old)
                r = self.upgrade()
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("The older install's repository could not be "
                              "read", r.stderr)
                self.assertIn("--version vX.Y.Z", r.stderr)
                self.assertIsNone(self.default_is())
                self.assertEqual(snapshot(old), before)
                r = self.upgrade("--version", "v0.3.0", ok=True)
                self.assertIn("default: v0.3.0  (in place of the older "
                              "install, whose repository could not be read; "
                              "channel stable)", r.stdout)
                self.assertNotIn("Next: make the folder for your taxes",
                                 r.stdout)
                self.assertEqual(self.runs("tjs", "x"), "copy v0.3.0: x")
                self.assertEqual(snapshot(old), before)

    def test_links_whose_folder_is_gone(self):
        self.launchers.mkdir(parents=True)
        for name in ("tjs", "taxjson"):
            (self.launchers / name).symlink_to(
                self.old / "venv" / "bin" / name)
        r = self.upgrade(ok=True)
        self.assertIn("default: v0.2.0  (in place of an older install's "
                      "links; channel stable)", r.stdout)
        self.assertNotIn("Next: make the folder for your taxes", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")

    def test_links_that_still_lead_into_it(self):
        old = self.old_layout("v0.2.0")
        # The launchers go elsewhere this time: the links stay, and the
        # text says what `tjs` there still runs and how to end it.
        mine = self.d / "mybin"
        r = self.upgrade(ok=True, TAXJSON_BIN=str(mine))
        link = self.launchers / "tjs"
        self.assertIn(f"It STILL runs when this is typed:\n     {link}\n",
                      r.stdout)
        self.assertIn(f"launchers there: TAXJSON_BIN={self.launchers}, and "
                      "upgrade again", r.stdout)
        self.assertNotIn("no longer runs it", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "older install v0.2.0: x")
        # `tjs versions` says the same until it is ended.
        line = [p for p in self.listed()["problems"] if "older install" in p]
        self.assertEqual(len(line), 1)
        self.assertIn(f"{link} STILL runs it, not the default", line[0])
        # Ended as the text says: the links are replaced.
        r = self.upgrade(ok=True, TAXJSON_BIN=str(self.launchers))
        self.assertIn("no longer runs it", r.stdout)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")
        self.assertTrue(old.is_dir())

    def test_a_wrapper_that_names_it_through_home_is_seen(self):
        self.old_layout("v0.2.0", links=False)
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "tjs").write_text(
            '#!/bin/sh\nexec "$HOME/.local/share/taxjson/venv/bin/tjs" "$' '@"\n')
        (mybin / "tjs").chmod(0o755)
        path = f"{mybin}:{self.env()['PATH']}"
        r = self.upgrade(ok=True, PATH=path)
        self.assertIn(f"It STILL runs when this is typed:\n     "
                      f"{mybin / 'tjs'}\n", r.stdout)

    def test_a_script_too_long_to_read_is_never_called_harmless(self):
        old = self.old_layout("v0.2.0", links=False)
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "tjs").write_text(
            "#!/bin/sh\n" + "# padding\n" * 8000
            + 'exec "$HOME/.local/share/taxjson/venv/bin/tjs" "$' '@"\n')
        (mybin / "tjs").chmod(0o755)
        path = f"{mybin}:{self.env()['PATH']}"
        r = self.upgrade(ok=True, PATH=path)
        self.assertIn("Whether this file still runs it could not be told (it "
                      "cannot be read, or is too long to read whole):\n"
                      f"     {mybin / 'tjs'}\n", r.stdout)
        self.assertNotIn("no longer runs it", r.stdout)
        line = [p for p in self.listed(PATH=f"{self.bin}:{path}")["problems"]
                if "older install" in p]
        self.assertIn("could not be told", line[0])
        self.assertNotIn("does not run it", line[0])
        # Its venv/bin itself on PATH: said by all, with what ends it.
        path = f"{old / 'venv' / 'bin'}:{self.env()['PATH']}"
        r = self.upgrade(ok=True, PATH=path)
        self.assertIn(f"To end that, take its folder off PATH: "
                      f"{old / 'venv' / 'bin'}", r.stdout)
        line = [p for p in self.listed(PATH=f"{self.bin}:{path}")["problems"]
                if "older install" in p]
        self.assertIn("STILL runs it", line[0])
        # ... and no launcher is ever written into the older folder.
        before = snapshot(old)
        r = self.upgrade(TAXJSON_BIN=str(old / "venv" / "bin"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is inside the older install", r.stderr)
        self.assertEqual(snapshot(old), before)

    def test_home_spelled_otherwise_and_a_script_through_home(self):
        """HOME through a link, and with a trailing slash; a wrapper on
        PATH that names the older install through $HOME: the installer
        says what `tjs versions` says."""
        self.old_layout("v0.2.0", links=False)
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "tjs").write_text(
            '#!/bin/sh\nexec "$HOME/.local/share/taxjson/venv/bin/tjs" "$'
            '@"\n')
        (mybin / "tjs").chmod(0o755)
        link = self.d / "homelink"
        link.symlink_to(self.home)
        path = f"{mybin}:{self.env()['PATH']}"
        for home in (str(link), f"{self.home}/"):
            with self.subTest(home=home):
                r = self.upgrade(ok=True, PATH=path, HOME=home)
                self.assertIn(f"It STILL runs when this is typed:\n     "
                              f"{mybin / 'tjs'}\n", r.stdout)
                self.assertNotIn("no longer runs it", r.stdout)
                line = [p for p in self.listed(
                    PATH=f"{self.bin}:{path}", HOME=home)["problems"]
                    if "older install" in p]
                self.assertIn("STILL runs it", line[0])

    def test_no_launcher_is_written_into_it_through_a_link(self):
        old = self.old_layout("v0.2.0")
        link = self.d / "innocent"
        link.symlink_to(old)
        above = self.d / "above"
        above.symlink_to(old.parent)
        before = snapshot(old)
        # Folders that are not there yet, `..`, `//`: the deepest folder
        # that exists is resolved.
        for where in (f"{link}/newbin", f"{link}/a/b",
                      f"{link}/venv/bin/../../x/y",
                      f"{above}/{old.name}/q/r",
                      f"{old.parent}//{old.name}//s/t"):
            with self.subTest(where=where):
                r = self.upgrade(TAXJSON_BIN=where)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("is inside the older install", r.stderr)
                self.assertEqual(snapshot(old), before)

    def test_a_tjs_that_cannot_be_read_is_said_so(self):
        if os.geteuid() == 0:
            self.skipTest("a file's mode does not stop uid 0")
        self.old_layout("v0.2.0", links=False)
        mybin = self.d / "mybin"
        mybin.mkdir()
        (mybin / "tjs").write_text("#!/bin/sh\n")
        (mybin / "tjs").chmod(0o111)
        r = self.upgrade(ok=True, PATH=f"{mybin}:{self.env()['PATH']}")
        self.assertIn("could not be told (it cannot be read, or is too long "
                      f"to read whole):\n     {mybin / 'tjs'}\n", r.stdout)
        self.assertNotIn("no longer runs it", r.stdout)

    def test_taxjson_dir_names_none_and_the_links_lead_into_one(self):
        """The older install at the default place, at v0.3.0, its links
        in ~/.local/bin; TAXJSON_DIR names a folder that is not there:
        the install the links lead into is the one converted, and the
        stable channel (v0.2.0) never takes it backwards."""
        old = self.old_layout("v0.3.0")
        before = snapshot(old)
        nowhere = str(self.d / "nowhere")
        r = self.upgrade(ok=True, TAXJSON_DIR=nowhere)
        self.assertIn("on v0.3.0, newer than stable (v0.2.0) — staying",
                      r.stdout)
        self.assertIn("default: v0.3.0  (was v0.3.0, the older install; "
                      "channel stable)", r.stdout)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertEqual(snapshot(old), before)
        # Its repository cannot be read: stopped, a release named is the
        # way on.
        self.tearDown()
        self.setUp()
        old = self.old_layout("v0.3.0")
        (old / ".git" / "HEAD").unlink()
        r = self.upgrade(TAXJSON_DIR=nowhere)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--version vX.Y.Z", r.stderr)
        self.assertIsNone(self.default_is())

    def test_an_install_on_a_branch_is_not_offered_the_removal(self):
        old = self.old_layout("v0.2.0")
        self.git(old, "checkout", "-q", "main")
        self.fake_copy("v0.9.0", capable=True, manager="v0.9.0")
        r = self.upgrade("--version", "v0.2.0", ok=True)
        self.assertIn("To remove it:\n     by hand: tjs uninstall "
                      "--older-install does not remove it (its checkout is "
                      "on a branch,", r.stdout)
        self.assertNotIn("     tjs uninstall --older-install\n", r.stdout)
        # ... nor a folder whose repository git cannot read.
        import shutil
        shutil.rmtree(old / ".git")
        r = self.upgrade("--version", "v0.2.0", ok=True)
        self.assertIn("To remove it:\n     by hand:", r.stdout)
        self.assertNotIn("     tjs uninstall --older-install\n", r.stdout)

    def test_a_channel_that_cannot_be_remembered_is_said(self):
        self.old_layout("v0.2.0", channel="dev")
        r = self.upgrade(STUB_FAIL_AT="mv:*/.config/taxjson/channel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("! the channel could not be remembered", r.stdout)
        self.assertIn("  the next upgrade may follow another; name it then: "
                      "tjs upgrade latest", r.stdout)
        self.assertEqual(self.remembered(), "dev")

    def test_its_tjs_is_the_only_one_with_the_version_commands(self):
        old = self.old_layout("v0.2.0")
        # The older install's tjs has the version commands (it is this
        # tree's), and no release of the repository has them: it is the
        # manager, by its path.
        exe = old / "venv" / "bin" / "tjs"
        exe.write_text(self.tjs.read_text().replace(str(self.tjs), str(exe)))
        r = self.upgrade(ok=True, TAXJSON_MANAGER=str(exe))
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{exe}\n")
        self.assertIn(f"this tjs runs them for every copy:\n         {exe}\n",
                      r.stdout)
        # A release that has them: its copy takes the role.
        self.real_release("v0.5.0")
        self.upgrade(ok=True, TAXJSON_MANAGER=str(exe))
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        self.assertTrue(old.is_dir())


class TestWhateverItHoldsItIsLeft(_Upgrades):
    """One row for each thing a user (or git, or the older installer) can
    have left in the folder. For every row the conversion leaves the
    folder byte for byte, .git included; and the look that `tjs uninstall
    --older-install` shows before it asks (lib/older_install `look`)
    reports what the row says: a finding, or, for what only git and the
    installer did, nothing."""

    COMMITS = "commit(s) in its repository that no branch of the repository"
    NOT_RELEASES = "not a file of the release: "
    CHANGED = "changed since the release: "
    IN_VENV = "in its venv, not a package's file: "

    def commit(self, old):
        (old / "f.txt").write_text("my work\n")
        self.git(old, "commit", "-q", "-am", "my work")

    # ---- the repository
    def row_a_staged_file(self, old):
        (old / "f.txt").write_text("edited\n")
        self.git(old, "add", "f.txt")
        return self.CHANGED + "f.txt"

    def row_a_stash(self, old):
        (old / "f.txt").write_text("edited\n")
        self.git(old, "stash", "-q")
        return "1 stash(es)"

    def row_a_branch_with_a_commit_of_its_own(self, old):
        self.git(old, "checkout", "-q", "-b", "mine")
        self.commit(old)
        self.git(old, "checkout", "-q", "refs/tags/v0.2.0")
        return self.COMMITS

    def row_a_tag_with_a_commit_of_its_own(self, old):
        self.commit(old)
        self.git(old, "tag", "-a", "v7.0.0", "-m", "mine")
        self.git(old, "checkout", "-q", "refs/tags/v0.2.0")
        return self.COMMITS

    def row_reflog_only_commit(self, old):
        self.commit(old)
        self.git(old, "checkout", "-q", "refs/tags/v0.2.0")
        return self.COMMITS

    def row_orig_head_after_reset(self, old):
        self.commit(old)
        self.git(old, "reset", "-q", "--hard", "refs/tags/v0.2.0")
        self.git(old, "reflog", "expire", "--expire=now", "--all")
        return self.COMMITS

    def row_replace_ref(self, old):
        self.commit(old)
        mine = self.git(old, "rev-parse", "HEAD")
        self.git(old, "reset", "-q", "--hard", "refs/tags/v0.2.0")
        self.git(old, "reflog", "expire", "--expire=now", "--all")
        (old / ".git" / "ORIG_HEAD").unlink()
        self.git(old, "update-ref", "refs/remotes/mine/work", mine)
        return self.COMMITS

    def row_alternates(self, old):
        other = self.d / "other-objects"
        other.mkdir()
        (old / ".git" / "objects" / "info").mkdir(exist_ok=True)
        (old / ".git" / "objects" / "info" / "alternates").write_text(
            f"{other}\n")
        return "it borrows objects from another repository"

    def row_user_hook(self, old):
        hook = old / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho mine\n")
        return "a git hook: .git/hooks/pre-commit"

    def row_user_file_in_dot_git(self, old):
        (old / ".git" / "my-notes.txt").write_text("mine\n")
        return "in its .git, not made by git: my-notes.txt"

    def row_a_merge_under_way(self, old):
        (old / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
        return "a git operation is under way (.git/MERGE_HEAD)"

    def row_a_linked_work_tree(self, old):
        self.git(old, "worktree", "add", "-q", "--detach",
                 str(self.d / "linked"), "v0.1.0")
        return "1 work tree(s) linked to it"

    def row_git_cannot_read_it(self, old):
        (old / ".git" / "HEAD").write_text("nonsense\n")
        return "git could not say", "refused"

    # ---- the index and the release's files
    def row_assume_unchanged(self, old):
        self.git(old, "update-index", "--assume-unchanged", "f.txt")
        (old / "f.txt").write_text("my edit\n")
        return "marked so that git shows no change to it"

    def row_skip_worktree(self, old):
        self.git(old, "update-index", "--skip-worktree", "f.txt")
        (old / "f.txt").write_text("my edit\n")
        return "marked so that git shows no change to it"

    def row_added_with_intent(self, old):
        (old / "new.txt").write_text("mine\n")
        self.git(old, "add", "-N", "new.txt")
        return self.CHANGED + "new.txt"

    def row_a_modified_file(self, old):
        (old / "f.txt").write_text("edited\n")
        return self.CHANGED + "f.txt"

    def row_a_deleted_file(self, old):
        (old / "CHANGELOG.md").unlink()
        return self.CHANGED + "CHANGELOG.md"

    def row_a_tracked_file_replaced_by_a_pipe(self, old):
        # (nothing may open it: a read of a pipe never ends)
        (old / "f.txt").unlink()
        os.mkfifo(old / "f.txt")
        return "a pipe: f.txt"

    # ---- files that are not the release's
    def row_a_file_of_the_users(self, old):
        (old / "notes.txt").write_text("mine\n")
        return self.NOT_RELEASES + "notes.txt"

    def row_a_folder_of_the_users(self, old):
        (old / "my-taxes" / "2025").mkdir(parents=True)
        (old / "my-taxes" / "2025" / "taxjson.toml").write_text("")
        return self.NOT_RELEASES + "my-taxes/2025/taxjson.toml"

    def row_an_ignored_file(self, old):
        with open(old / ".git" / "info" / "exclude", "a") as f:
            f.write("secret.txt\n")
        (old / "secret.txt").write_text("mine\n")
        return self.NOT_RELEASES + "secret.txt"

    def row_user_file_in_pycache(self, old):
        (old / "scripts" / "__pycache__").mkdir()
        (old / "scripts" / "__pycache__" / "taxes-2025.csv").write_text("x")
        return self.NOT_RELEASES + "scripts/__pycache__/taxes-2025.csv"

    def row_user_project_in_egg_info_named_dir(self, old):
        (old / "mytaxes.egg-info").mkdir()
        (old / "mytaxes.egg-info" / "taxjson.toml").write_text("mine\n")
        return self.NOT_RELEASES + "mytaxes.egg-info/taxjson.toml"

    def row_a_repository_inside_it(self, old):
        self.git(old, "init", "-q", "nested")
        return self.NOT_RELEASES + "nested/.git/HEAD"

    def row_a_name_with_a_newline(self, old):
        (old / "x\nvenv").mkdir()
        (old / "x\nvenv" / "mine.txt").write_text("x")
        # (printed with its control character escaped)
        return self.NOT_RELEASES + "x\\nvenv/mine.txt"

    def row_a_pipe(self, old):
        os.mkfifo(old / "queue")
        return "a pipe: queue"

    # ---- venv/
    def row_user_project_in_venv(self, old):
        (old / "venv" / "my-taxes").mkdir()
        (old / "venv" / "my-taxes" / "taxjson.toml").write_text("mine\n")
        return self.IN_VENV + "venv/my-taxes/taxjson.toml"

    def row_venv_bin_user_script(self, old):
        (old / "venv" / "bin" / "backup-my-taxes.sh").write_text("#!/bin/sh\n")
        return self.IN_VENV + "venv/bin/backup-my-taxes.sh"

    def row_venv_site_packages_notes(self, old):
        (old / "venv" / "lib" / "python3.12" / "site-packages"
         / "my_notes.txt").write_text("mine\n")
        return self.IN_VENV + "venv/lib/python3.12/site-packages/my_notes.txt"

    def row_unreadable_file_in_venv(self, old):
        secret = old / "venv" / "lib" / "secret.kdbx"
        secret.write_text("mine\n")
        secret.chmod(0)
        return self.IN_VENV + "venv/lib/secret.kdbx"

    def row_a_link_out_of_venv(self, old):
        mine = self.d / "my-data"
        mine.mkdir()
        (old / "venv" / "lib" / "data").symlink_to(mine)
        return self.IN_VENV + "venv/lib/data"

    def row_a_venv_with_no_list_of_packages(self, old):
        (old / "venv" / "lib" / "python3.12" / "site-packages"
         / "taxjson-0.0.0.dist-info" / "RECORD").unlink()
        return "its venv/ has no list of installed packages"

    # ---- what only git, Python and the older installer did: nothing found
    def row_untouched(self, old):
        return None

    def row_after_git_gc(self, old):
        self.git(old, "gc", "-q")
        return None

    def row_the_installers_own_pull_on_its_dev_channel(self, old):
        self.git(old, "checkout", "-q", "main")
        self.git(old, "reset", "-q", "--hard", "refs/tags/v0.1.0")
        self.git(old, "pull", "-q", "--ff-only", "origin", "main")
        self.git(old, "checkout", "-q", "refs/tags/v0.3.0")
        self.assertTrue((old / ".git" / "ORIG_HEAD").is_file())
        return None

    def row_a_branch_the_repository_withdrew(self, old):
        self.git(self.dev, "checkout", "-q", "-b", "topic")
        (self.dev / "t.txt").write_text("topic\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "topic")
        self.git(self.dev, "push", "-q", "origin", "topic")
        self.git(old, "fetch", "-q", "origin")
        self.git(self.dev, "push", "-q", "origin", ":topic")
        self.git(self.dev, "checkout", "-q", "main")
        return None

    def row_compiled_files_and_the_projects_egg_info(self, old):
        (old / "scripts" / "__pycache__").mkdir()
        (old / "scripts" / "__pycache__" / "x.cpython-312.pyc").write_text("")
        (old / "taxjson.egg-info").mkdir()
        (old / "taxjson.egg-info" / "PKG-INFO").write_text("")
        (old / "venv" / "pip-install.log").write_text("")
        return None

    def row_head_on_the_main_branch(self, old):
        self.git(old, "checkout", "-q", "main")
        return None

    def row_another_origin(self, old):
        self.git(old, "remote", "set-url", "origin", str(self.public))
        return None

    def test_every_row_is_reported_as_it_is_and_left_byte_for_byte(self):
        rows = sorted(n[4:] for n in dir(self) if n.startswith("row_"))
        self.assertGreaterEqual(len(rows), 40)
        for row in rows:
            with self.subTest(row=row):
                self.tearDown()
                self.setUp()
                old = self.old_layout("v0.2.0")
                want = getattr(self, "row_" + row)(old)
                want, refused = (want if isinstance(want, tuple)
                                 else (want, None))
                before = snapshot(old)
                info = oi.look(old)
                said = "\n".join(info["found"] + info["notes"])
                if want is None:
                    self.assertEqual(info["found"], [])
                    self.assertEqual(info["notes"], [])
                    self.assertIn("Among what was compared, nothing was "
                                  "found beside", " ".join(oi.said(info)))
                else:
                    self.assertIn(want, said)
                # (the look itself changes nothing)
                self.assertEqual(snapshot(old), before)
                r = self.upgrade()
                if refused:
                    # A repository that cannot be read is not "at no
                    # release": nothing is built or switched; a release
                    # named is the way on.
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("The older install's repository could not "
                                  "be read", r.stderr)
                    self.assertIn("--version vX.Y.Z", r.stderr)
                    self.assertIsNone(self.default_is())
                    self.assertEqual(snapshot(old), before)
                    self.assertTrue((self.launchers / "tjs").is_symlink())
                    r = self.upgrade("--version", "v0.2.0")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(snapshot(old), before)
                self.assertRegex(self.default_is(), r"^v0\.[23]\.0$")
                self.assertIn("The older install is left where it is, "
                              "untouched", r.stdout)
                self.assertEqual(self.runs("tjs", "x"),
                                 f"copy {self.default_is()}: x")
                self.assertEqual(sorted(os.listdir(old.parent)),
                                 ["taxjson", "taxjson-versions"])

    def test_what_the_older_installer_really_leaves_is_left_too(self):
        r = self.old_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.launchers / "tjs").is_symlink())
        before = snapshot(self.old)
        self.upgrade(ok=True)
        self.assertEqual(snapshot(self.old), before)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")
        info = oi.look(self.old)
        self.assertEqual((info["found"], info["notes"], info["release"]),
                         ([], [], "v0.2.0"))


class TestAfterTheConversion(_Upgrades):

    def test_tjs_default_names_the_upgrade_before_and_works_after(self):
        old = self.old_layout("v0.2.0")
        self.install("v0.3.0")
        r = self.run_tjs("default")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no default is set: this machine runs an install of "
                      f"the layout before the copies ({old})", r.stderr)
        self.assertIn("`tjs upgrade` converts it", r.stderr)
        r = self.run_tjs("default", "v0.3.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is the link of an install of the layout before the "
                      "copies", r.stderr)
        self.assertIn("`tjs upgrade` converts it", r.stderr)
        self.assertIsNone(self.default_is())
        self.assertTrue((self.launchers / "tjs").is_symlink())
        st = self.listed()
        self.assertEqual(st["old_install"], str(old))
        self.assertTrue(any("`tjs upgrade` converts it" in p
                            and "left, untouched" in p
                            for p in st["problems"]), st["problems"])
        # Converted: the default moves by the command.
        self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.2.0")
        r = self.run_tjs("default", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.3.0: x")

    def test_tjs_versions_shows_it_with_the_line_that_removes_it(self):
        old = self.old_layout("v0.2.0")
        self.upgrade(ok=True)
        st = self.listed()
        self.assertEqual(st["old_install"], str(old))
        line = [p for p in st["problems"] if "older install" in p]
        self.assertEqual(len(line), 1, st["problems"])
        self.assertIn(f"To remove it: {REMOVE}", line[0])
        r = self.run_tjs("versions")
        self.assertIn(f"! an older install is still at {old}", r.stdout)

    def test_what_an_older_installer_makes_since_is_left_and_said(self):
        self.old_layout("v0.1.0")
        self.upgrade(ok=True)
        before = {n: (self.launchers / n).read_text()
                  for n in ("tjs", "taxjson")}
        # An older release's install line, run on the converted machine:
        # it moves its one checkout, leaves the launchers (to it they are
        # another program's, said), and remembers its channel.
        r = self.old_installer("--channel", "dev")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("is another program's", r.stdout)
        self.assertEqual({n: (self.launchers / n).read_text()
                          for n in ("tjs", "taxjson")}, before)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.remembered(), "dev")
        # The next run of this installer: the channel becomes latest,
        # said; the default follows it; that checkout is left, said.
        tree = snapshot(self.old)
        r = self.upgrade(ok=True)
        self.assertIn("was dev (the main branch", r.stdout)
        self.assertEqual(self.remembered(), "latest")
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertNotIn("layout before the copies is here", r.stdout)
        self.assertIn("The older install is left where it is, untouched",
                      r.stdout)
        self.assertEqual(snapshot(self.old), tree)
        self.assertEqual(self.runs("tjs", "x"), "copy v0.3.0: x")

    def test_a_program_of_it_that_is_running_is_not_disturbed(self):
        old = self.old_layout("v0.2.0")
        prog = old / "venv" / "bin" / "taxjson-wait"
        prog.write_text(f"#!/bin/sh\nwhile [ -e '{self.hold}' ]; do sleep "
                        "0.05; done\necho done\n")
        prog.chmod(0o755)
        self.hold.write_text("")
        p = subprocess.Popen([str(prog)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, text=True,
                             env=self.env())
        try:
            self.upgrade(ok=True)
            self.assertTrue(prog.is_file())
        finally:
            self.hold.unlink()
        self.assertEqual(p.communicate(timeout=60)[0], "done\n")


class TestTheClosingLinesFit(_Upgrades):
    """Every line of what an upgrade says last fits the owner's terminal
    (under 117 columns) with a HOME of 40 characters or more: paths
    stand on lines of their own."""

    def setUp(self):
        super().setUp()
        # A HOME padded to 40 characters inside the test's own folder
        # (longer when that folder's own path is long: never shorter).
        home = self.d / ("h" * max(4, 40 - len(str(self.d)) - 1))
        home.mkdir()
        self.assertGreaterEqual(len(str(home)), 40)
        self.home = home
        self.versions = home / ".local" / "share" / "taxjson-versions"
        self.config = home / ".config" / "taxjson"
        self.launchers = home / ".local" / "bin"
        self.pointer = self.versions / vs.DEFAULT_FILE
        self.old = home / ".local" / "share" / "taxjson"
        self.chfile = self.config / "channel"
        # (the lines are measured for a HOME of 40: what a longer one
        # adds is the path's own)
        self.room = 117 + len(str(home)) - 40

    def fits(self, r, *needles):
        import re
        out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
        for needle in needles:
            self.assertIn(needle, out)
        closing = out[out.index("== Default"):]
        for line in closing.splitlines():
            self.assertLess(len(line), self.room, line)
        return out

    def test_each_closing_block(self):
        self.fits(self.upgrade(ok=True), "✅ taxjson v0.2.0 installed")
        self.fits(self.upgrade(ok=True), "nothing to upgrade")
        self.set_channels("v0.3.0")
        self.fits(self.upgrade(ok=True), "default: v0.3.0  (was v0.2.0;")
        self.fits(self.upgrade("--version", "v0.1.0", "--without-fetch",
                               ok=True), "named, the channel stays")

    def test_each_conversion_block(self):
        self.old_layout("v0.1.0")
        self.fits(self.upgrade(ok=True),
                  "The older install is left where it is, untouched",
                  "the older install's link is replaced by the launcher",
                  "no longer runs it")
        # Left, and still run; another program's `tjs`.
        self.tearDown()
        self.setUp()
        self.old_layout("v0.2.0")
        self.fits(self.upgrade(ok=True, TAXJSON_BIN=str(self.home / "bin2")),
                  "It STILL runs when this is typed:")
        self.tearDown()
        self.setUp()
        self.launchers.mkdir(parents=True)
        (self.launchers / "tjs").symlink_to(
            self.d / "elsewhere" / "venv" / "bin" / "tjs")
        self.fits(self.upgrade(ok=True), "is not taxjson's",
                  "If that is an older install of taxjson")
        # With a release that has the command, the removal line.
        self.tearDown()
        self.setUp()
        self.real_release("v0.5.0")
        self.old_layout("v0.2.0")
        self.fits(self.upgrade(ok=True), REMOVE)


class TestAnOlderInstallOfAnotherRepository(_Upgrades):
    """The older install is a checkout of a second repository: the same
    history up to v0.1.0, then commits of its own, one a release, under
    the same release names (a publisher's copy of the repository). The
    versions folder's repository has none of those commits."""

    def setUp(self):
        super().setUp()
        self.pub = self.d / "pub"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.pub))
        self.git(self.pub, "checkout", "-q", "-B", "main", "refs/tags/v0.1.0")
        for tag in self.git(self.pub, "tag", "-l").split():
            if tag != "v0.1.0":
                self.git(self.pub, "tag", "-d", tag)
        for tag in ("v0.2.0", "v0.3.0"):
            self.pub_release(tag)

    def pub_release(self, tag):
        (self.pub / "f.txt").write_text(f"published {tag}\n")
        self.git(self.pub, "commit", "-q", "-am", f"publish {tag}")
        self.git(self.pub, "tag", "-a", tag, "-m", f"taxjson {tag}")

    def test_a_channel_never_takes_it_below_its_own_release(self):
        # On its v0.3.0; stable is v0.2.0. By the folder's repository
        # alone it would be "v0.1.0+2 commits" and go to v0.2.0.
        old = self.old_layout("v0.3.0", origin=self.pub)
        before = snapshot(old)
        own = (f"the older install is v0.3.0 by its own repository's tags "
               f"({self.pub})")
        other = (f"   note: the older install is another repository's "
                 f"({self.pub});\n   the copies are built from this "
                 f"folder's repository\n")
        r = self.upgrade(TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for line in (own, other, "newer than stable (v0.2.0) — staying",
                     "the default would become v0.3.0 (it is v0.3.0, the "
                     "older install)"):
            self.assertIn(line, r.stdout)
        self.assertNotIn("v0.1.0+", r.stdout)
        self.assertIsNone(self.default_is())
        r = self.upgrade(ok=True)
        for line in (own, other, "newer than stable (v0.2.0) — staying",
                     "default: v0.3.0  (was v0.3.0, the older install; "
                     "channel stable)"):
            self.assertIn(line, r.stdout)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertEqual(self.runs("tjs", "x"), "copy v0.3.0: x")
        self.assertEqual(snapshot(old), before)
        # The closing lines, `tjs versions` and the removal agree: the
        # command does not remove another repository's checkout.
        self.assertIn("To remove it:\n     by hand: tjs uninstall "
                      "--older-install does not remove it", r.stdout)
        self.assertNotIn("     tjs uninstall --older-install\n", r.stdout)
        said = [p for p in self.listed()["problems"] if "has a venv/" in p]
        self.assertIn("is not taken for an older install of taxjson (it is "
                      "not a checkout of this machine's taxjson repository",
                      said[0])
        r = self.run_tjs("uninstall", "--older-install", "--yes")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Why: it is not a checkout of this machine's taxjson "
                      "repository", r.stderr)
        self.assertEqual(snapshot(old), before)

    def test_a_release_named_goes_where_it_is_named(self):
        old = self.old_layout("v0.3.0", origin=self.pub)
        before = snapshot(old)
        r = self.upgrade("--version", "v0.2.0", ok=True)
        self.assertIn("release v0.2.0 (named: the stable channel stays the "
                      "one followed)", r.stdout)
        self.assertIn("default: v0.2.0  (was v0.3.0, the older install; "
                      "channel stable)", r.stdout)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(snapshot(old), before)

    def test_its_own_release_is_none_of_the_folders_repository(self):
        self.pub_release("v0.9.0")
        old = self.old_layout("v0.9.0", origin=self.pub)
        before = snapshot(old)
        for env in ({"TAXJSON_DRY_RUN": "1"}, {}):
            r = self.upgrade(**env)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("The older install is on v0.9.0, which is no "
                          "release of", r.stderr)
            self.assertIn("a channel never takes an install backwards",
                          r.stderr)
            self.assertIn("--version vX.Y.Z", r.stderr)
            self.assertIsNone(self.default_is())
            self.assertEqual(snapshot(old), before)
        # The release named is gone to; no way back is offered that the
        # folder's repository cannot build.
        r = self.upgrade("--version", "v0.3.0", ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertIn("default: v0.3.0  (was v0.9.0, the older install; "
                      "channel stable)", r.stdout)
        self.assertIn("v0.9.0 is not installed as a copy, and no copy of it "
                      "can be built from this folder's repository\n"
                      f"(it is no release of {self.origin}).\n"
                      "The older install's folder is still there, "
                      "untouched.", r.stdout)
        for gone in ("tjs install v0.9.0", "tjs default v0.9.0",
                     "compare-versions v0.9.0"):
            self.assertNotIn(gone, r.stdout)
        self.assertEqual(snapshot(old), before)
        r = self.run_tjs("install", "v0.9.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_a_release_the_folders_repository_has_too_can_be_gone_back_to(self):
        old = self.old_layout("v0.3.0", origin=self.pub)
        r = self.upgrade("--version", "v0.2.0", ok=True)
        self.assertIn("v0.3.0 is not installed as a copy.  Back: tjs install "
                      "v0.3.0, then tjs default v0.3.0", r.stdout)
        self.assertIn("tjs compare-versions v0.3.0 v0.2.0", r.stdout)
        self.assertTrue(old.is_dir())

    def test_own_tags_that_cannot_be_read_are_not_no_tags(self):
        # One tag of its own, of any name, whose object is gone: git lists
        # none of the tags. That is "not read", never "no release of its
        # own" (the channel would take it from v0.3.0 to v0.2.0).
        old = self.old_layout("v0.3.0", origin=self.pub)
        self.git(old, "tag", "-a", "aaa", "-m", "a note")
        sha = self.git(old, "rev-parse", "refs/tags/aaa").strip()
        lost = old / ".git" / "objects" / sha[:2] / sha[2:]
        lost.chmod(0o644)
        lost.unlink()
        before = snapshot(old)
        for env in ({"TAXJSON_DRY_RUN": "1"}, {}):
            r = self.upgrade(**env)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("The older install's repository could not be read",
                          r.stderr)
            self.assertIn("nothing was built or switched", r.stderr)
            self.assertIn("--version vX.Y.Z", r.stderr)
            self.assertNotIn("v0.1.0+", r.stdout + r.stderr)
            self.assertIsNone(self.default_is())
            self.assertEqual(sorted(p.name for p in self.versions.glob("v*")),
                             [])
            self.assertEqual(snapshot(old), before)
        r = self.upgrade("--version", "v0.3.0", ok=True)
        self.assertIn("default: v0.3.0  (in place of the older install, "
                      "whose repository could not be read; channel stable)",
                      r.stdout)
        self.assertEqual(snapshot(old), before)

    def test_an_origin_only_spelled_otherwise_is_not_another_repository(self):
        # The same repository under another spelling of its address: its
        # HEAD is a commit of the folder's repository.
        old = self.old_layout("v0.2.0")
        self.git(old, "remote", "set-url", "origin", f"file://{self.origin}")
        r = self.upgrade(ok=True)
        self.assertNotIn("another repository's", r.stdout)
        self.assertIn("To remove it:", r.stdout)
        self.assertNotIn("does not remove it", r.stdout)
        self.assertEqual(self.default_is(), "v0.2.0")
