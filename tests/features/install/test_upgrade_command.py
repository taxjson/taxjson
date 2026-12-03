"""`tjs upgrade`: the installer's upgrade, typed as a command.

It runs this taxjson's install.sh from a private temporary copy that
takes the command's place, so the folder it came from may be removed
under it. Alone it follows the remembered channel; a channel's name is
followed from then on; a release is gone to once. It is a version
command: handed to the manager from any copy, refused when a copy is
asked to run it for itself. Typed in an install of the layout before
the copies, it converts that install. Local made-up repositories and
python stand-ins only.
"""
import os
import subprocess
import sys

from _support.release_upgrades import _Upgrades
from taxjson.lib import versions as vs


class TestUpgradeCommand(_Upgrades):

    def setUp(self):
        super().setUp()
        self.tmp = self.d / "tmp"
        self.tmp.mkdir()

    def tjs_upgrade(self, *args, **env):
        return self.run_tjs("upgrade", *args, TMPDIR=str(self.tmp), **env)

    def test_alone_it_follows_the_channel_and_says_what_changed(self):
        r = self.tjs_upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.remembered(), "stable")
        self.assertIn("✅ taxjson v0.2.0 installed", r.stdout)
        # The tjs that ran it is recorded as the manager (no release
        # here has the version commands), and the temporary copy of the
        # installer is gone.
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")
        self.assertEqual(list(self.tmp.iterdir()), [])
        # Nothing newer: said, exit 0.
        r = self.tjs_upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default v0.2.0 is the stable release: nothing to "
                      "upgrade", r.stdout)
        # A newer release on the channel: what the default was and is,
        # that the old copy stays, how to go back, remove and compare.
        self.set_channels("v0.3.0")
        r = self.tjs_upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout.splitlines()
        at = out.index("default: v0.3.0  (was v0.2.0; channel stable)")
        self.assertEqual(out[at + 1:at + 3], [
            "v0.2.0 stays installed.  Back: tjs default v0.2.0   "
            "Remove: tjs uninstall v0.2.0",
            "What the release asks of you: docs/upgrading.md.  Compare in "
            "a project: tjs compare-versions v0.2.0 v0.3.0"])
        self.assertTrue((self.versions / "v0.2.0" / "bin" / "tjs").is_file())
        self.assertEqual(self.runs(), "taxjson 0.3.0")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_a_channel_is_followed_and_a_release_is_gone_to_once(self):
        r = self.tjs_upgrade("beta")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.default_is(), self.remembered()),
                         ("v0.3.0", "beta"))
        for name in ("v0.1.0", "0.2.0"):
            with self.subTest(name=name):
                r = self.tjs_upgrade(name)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.default_is(),
                                 "v" + name.lstrip("v"))
                self.assertEqual(self.remembered(), "beta")
                self.assertIn("named, the channel stays beta", r.stdout)
        # The shell's TAXJSON_CHANNEL and TAXJSON_DRY_RUN are not the
        # command's: its argument and its option are.
        r = self.tjs_upgrade(TAXJSON_CHANNEL="stable", TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.default_is(), self.remembered()),
                         ("v0.3.0", "beta"))

    def test_a_dry_run_changes_nothing(self):
        r = self.tjs_upgrade("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("channel stable → release v0.2.0", r.stdout)
        self.assertIn("(dry run: nothing was built or changed)", r.stdout)
        self.assertFalse(self.versions.exists())
        self.assertIsNone(self.remembered())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_what_it_refuses(self):
        for args, env, needle in (
                (("dev",), {}, "there is no dev channel: an install is a "
                               "release"),
                (("nightly",), {}, "'nightly' is neither a channel nor a "
                                   "release"),
                (("v1",), {}, "'v1' is neither a channel nor a release"),
                ((), {"TAXJSON_OFFLINE": "1"},
                 "an upgrade reads the releases of the repository, and "
                 "TAXJSON_OFFLINE is set"),
                (("--dry-run",), {"TAXJSON_OFFLINE": "1"},
                 "TAXJSON_OFFLINE is set")):
            env = dict({"TAXJSON_OFFLINE": "0"}, **env)
            with self.subTest(args=args, env=env):
                r = self.tjs_upgrade(*args, **env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(needle, r.stderr)
                self.assertFalse(self.versions.exists())
                self.assertEqual(list(self.tmp.iterdir()), [])
        r = self.tjs_upgrade("stable", "beta")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        # A release that is not there: refused, exit 2, as `tjs install`
        # of it; nothing of the temporary installer is left behind, also
        # when the installer stops at its first lines.
        r = self.tjs_upgrade("v9.9.9")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("There is no release v9.9.9", r.stderr)
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "channel").write_text("garbage\n")
        r = self.tjs_upgrade()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])
        # A knob that is gone is said.
        (self.config / "channel").unlink()
        r = self.upgrade(TAXJSON_REMEMBER_CHANNEL="0", TAXJSON_DRY_RUN="1")
        self.assertIn("TAXJSON_REMEMBER_CHANNEL is not used any more",
                      r.stderr)

    def test_the_last_lines_say_what_is_so(self):
        import shutil
        self.upgrade(ok=True)
        # The default's program is gone: the upgrade builds it again in
        # place, and says that, not "nothing to upgrade".
        shutil.rmtree(self.versions / "v0.2.0" / "venv")
        r = self.upgrade(ok=True)
        self.assertIn("default v0.2.0 was built again in place: nothing "
                      "else to upgrade", r.stdout)
        self.assertNotIn("is the stable release: nothing to upgrade",
                         r.stdout)
        # The copy left behind is not its release any more: "Back" names
        # what works (`tjs default` of it would refuse).
        (self.versions / "v0.2.0" / "f.txt").write_text("edited\n")
        self.set_channels("v0.3.0")
        r = self.upgrade(ok=True)
        self.assertIn("v0.2.0 stays installed, but is not its release any "
                      "more.  Back: tjs install v0.2.0 --rebuild, then tjs "
                      "default v0.2.0", r.stdout)
        self.assertNotIn("Back: tjs default v0.2.0 ", r.stdout)

    def test_what_a_killed_upgrade_left_in_the_temporary_folder_is_swept(self):
        import time
        old = self.tmp / "taxjson-upgrade-old1"
        new = self.tmp / "taxjson-upgrade-new1"
        other = self.tmp / "taxjson-upgrade-mine"
        mine = self.tmp / "taxjson-upgrade-kit"
        for folder in (old, new, other, mine):
            folder.mkdir()
            (folder / "install.sh").write_text("#!/bin/sh\n")
        # (the command's own folders carry its mark; a folder of the
        # user's that merely has the name, and a copy of the installer
        # in it, has none)
        for folder in (old, new, other):
            (folder / vs.UPGRADE_MARK).write_text("written by tjs upgrade\n")
        (other / "notes.txt").write_text("mine\n")
        long_ago = time.time() - 3 * 86400
        for folder in (old, other, mine):
            os.utime(folder, (long_ago, long_ago))
        r = self.tjs_upgrade("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Only a folder of that name, a day old, holding the installer
        # and nothing else.
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         ["taxjson-upgrade-kit", "taxjson-upgrade-mine",
                          "taxjson-upgrade-new1"])
        # The installer run from such a folder of the user's leaves it.
        import shutil
        from _support.release_channel_repos import REPO
        shutil.copy(REPO / "install.sh", mine / "install.sh")
        r = subprocess.run(["bash", str(mine / "install.sh"), "--help"],
                           capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((mine / "install.sh").is_file())

    def test_a_remote_that_cannot_be_read_is_the_installers_exit_code(self):
        self.tjs_upgrade()
        self.set_channels("v0.3.0")
        self.origin.rename(self.d / "away.git")
        try:
            r = self.tjs_upgrade()
        finally:
            (self.d / "away.git").rename(self.origin)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Could not read the releases", r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_it_is_listed_with_the_version_commands(self):
        r = self.run_tjs("help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("upgrade", r.stdout)
        r = self.run_tjs("upgrade", "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for word in ("stable, beta or latest", "vX.Y.Z", "--dry-run",
                     "tjs default vOLD", "tjs compare-versions"):
            self.assertIn(word, " ".join(r.stdout.split()))
        self.assertIn("upgrade", vs.MANAGER_CMDS)


class TestUpgradeFromACopy(_Upgrades):
    """The default is a release that has the version commands: its copy
    is the manager, and `tjs upgrade` typed to the launcher runs there."""

    def setUp(self):
        super().setUp()
        self.real_release("v0.5.0")
        self.upgrade("--channel", "latest", ok=True)
        self.copy = self.versions / "v0.5.0"
        self.realify(self.copy)

    def test_the_launcher_hands_it_to_the_manager_copy(self):
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        r = self.launch("upgrade")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default v0.5.0 is the latest release: nothing to "
                      "upgrade", r.stdout)
        # A newer release: built beside by the manager's own installer,
        # the default and the manager move to it, the old copy stays.
        self.real_release("v0.6.0")
        r = self.launch("upgrade")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default: v0.6.0  (was v0.5.0; channel latest)",
                      r.stdout)
        self.assertEqual(self.default_is(), "v0.6.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.6.0\n")
        self.assertTrue((self.copy / "venv" / "bin" / "tjs").is_file())
        # Back, by the command the closing lines name.
        self.realify(self.versions / "v0.6.0")
        r = self.launch("default", "v0.5.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.5.0")

    def test_a_shell_that_is_switched_is_told_it_keeps_its_version(self):
        self.real_release("v0.6.0")
        for env, line in (
                ({"TAXJSON_USE": "v0.5.0"},
                 "! this shell is switched to v0.5.0 (tjs use): it keeps "
                 "running that; tjs use alone goes to the default"),
                ({"TAXJSON_VERSION": "v0.5.0"},
                 "! TAXJSON_VERSION=v0.5.0 is set in this shell: its "
                 "commands run that version, not the default")):
            with self.subTest(env=env):
                self.launch("default", "v0.5.0")
                r = self.launch("upgrade", **env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.default_is(), "v0.6.0")
                self.assertIn(line, r.stdout)
                self.realify(self.versions / "v0.6.0")
        # Not switched: no such line.
        self.launch("default", "v0.5.0")
        r = self.launch("upgrade")
        self.assertNotIn("! ", r.stdout)

    def test_a_copy_does_not_run_it_for_itself(self):
        # Chained after another command, to the copy's own program: the
        # copy refuses the line whole.
        exe = self.copy / "venv" / "bin" / "tjs"
        r = subprocess.run([str(exe), "help", "--", "upgrade"],
                           capture_output=True, text=True, env=self.env(),
                           cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("`upgrade` is a version command, and it is not alone",
                      r.stderr)
        # A copy that is not the manager, asked by its path: refused,
        # naming who runs it.
        self.real_release("v0.6.0")
        r = self.launch("upgrade")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = subprocess.run([str(exe), "upgrade", "v0.5.0"],
                           capture_output=True, text=True, env=self.env(),
                           cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("`upgrade` is a version command: the manager runs it",
                      r.stderr)
        self.assertEqual(self.default_is(), "v0.6.0")


class TestUpgradeTypedInAnOlderInstall(_Upgrades):
    """An older installer put a release that has `tjs upgrade` into the
    layout before the copies (its install line is the stable release's):
    the command typed there converts the machine."""

    def test_it_converts_the_install_it_was_typed_in(self):
        self.real_release("v0.5.0")
        old = self.old_layout("v0.5.0", channel="latest")
        for name in ("tjs", "taxjson"):
            exe = old / "venv" / "bin" / name
            exe.write_text(
                "#!/bin/sh\n"
                f"exec {sys.executable} -P -c \"import sys; "
                f"sys.path.insert(0, '{old}/src'); sys.argv[0] = '{exe}'; "
                "from taxjson.cli.main import main; main()\" \"$" "@\"\n")
        tmp = self.d / "tmp"
        tmp.mkdir()
        # Typed as the user types it: `tjs`, the link in ~/.local/bin.
        r = self.launch("upgrade", TMPDIR=str(tmp))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("an install of the layout before the copies is "
                      f"here (v0.5.0):\n     {old}\n", r.stdout)
        self.assertEqual(self.default_is(), "v0.5.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        for name in ("tjs", "taxjson"):
            self.assertFalse((self.launchers / name).is_symlink())
        # The folder the command ran from is gone, and nothing is left
        # of the temporary installer.
        # The folder the command ran from is left, untouched; nothing is
        # left of the temporary installer; and the command that removes
        # the folder, typed to the new default, does.
        self.assertIn("The older install is left where it is, untouched",
                      r.stdout)
        self.assertIn("tjs uninstall --older-install", r.stdout)
        self.assertTrue((old / "venv" / "bin" / "tjs").is_file())
        self.assertEqual(list(tmp.iterdir()), [])
        self.assertEqual(self.runs("tjs", "x"), "copy v0.5.0: x")
        self.realify(self.versions / "v0.5.0")
        r = self.launch("uninstall", "--older-install", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(old.exists())
        self.assertEqual(sorted(os.listdir(self.launchers)),
                         ["taxjson", "tjs"])
