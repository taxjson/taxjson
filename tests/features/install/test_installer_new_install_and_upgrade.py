"""The installer with no mode option: a new install and an upgrade are
one path, on copies.

A new user gets the stable release as a copy in the versions folder,
made the default (launcher scripts in ~/.local/bin), and the channel
remembered. Running it again is the upgrade: the newer release is built
beside the one in use, the default moves, the older copy stays. A
channel never goes backwards; a version named goes there once and
leaves the channel. A dry run and a remote that cannot be read change
nothing. A release from before the version commands gets the newest
release that has them beside it, to run them. Every remote here is a
local made-up repository; the Pythons are stand-ins.
"""
import os

from _support.release_upgrades import _Upgrades
from taxjson.lib import versions as vs
from taxjson.lib import channels as ch


def _tree(folder):
    """Every path under `folder` with what it is: a snapshot to compare
    (all but the mirror's FETCH_HEAD, which git rewrites at each try)."""
    out = {}
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            if name == "FETCH_HEAD":    # git's note of its last fetch
                continue
            p = os.path.join(root, name)
            rel = os.path.relpath(p, folder)
            if os.path.islink(p):
                out[rel] = "link " + os.readlink(p)
            elif os.path.isdir(p):
                out[rel] = "dir"
            else:
                with open(p, "rb") as f:
                    out[rel] = f.read()
    return out


class TestNewInstall(_Upgrades):

    def test_stable_by_default_as_a_copy_that_is_the_default(self):
        r = self.upgrade(ok=True)
        copy = self.versions / "v0.2.0"
        self.assertEqual((copy / ch.PINNED_MARKER).read_text(), "v0.2.0\n")
        self.assertEqual(self.git(copy, "describe", "--tags",
                                  "--exact-match"), "v0.2.0")
        self.assertIn(f"-e {copy}", self.piplog.read_text())
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.remembered(), "stable")
        # The launchers: scripts of this versions folder, never links;
        # both names run the default copy.
        for name in ("tjs", "taxjson"):
            exe = self.launchers / name
            self.assertFalse(exe.is_symlink())
            self.assertIn(vs.LAUNCH_SIGN, exe.read_text())
            self.assertEqual(self.runs(name), "taxjson 0.2.0")
        self.assertEqual((self.versions / vs.LAUNCHERS_FILE).read_text(),
                         f"{self.launchers}\n")
        self.assertEqual((self.versions / vs.LAYOUT_FILE).read_text(),
                         f"{vs.MANAGER_API}\n")
        # Nothing of the layout before the copies, and no lock left.
        self.assertFalse(self.old.exists())
        self.assertEqual(
            [p.name for p in self.versions.iterdir() if "lock" in p.name], [])
        self.assertIn("channel stable → release v0.2.0", r.stdout)
        self.assertIn("✅ taxjson v0.2.0 installed", r.stdout)
        # (no release of this repository has `tjs upgrade` yet: the
        # closing text names what answers on this machine)
        self.assertIn("Upgrade later: run this installer line again",
                      r.stdout)
        self.assertNotIn("Upgrade later: tjs upgrade", r.stdout)
        self.assertIn("is not on your PATH", r.stdout)
        self.assertNotIn("re-running this installer", r.stdout + r.stderr)
        self.assertNotIn("dev", r.stdout.split("Upgrade later")[1])

    def test_a_channel_by_flag_and_by_environment(self):
        for how, want, channel in (
                ((("--channel", "beta"), {}), "v0.3.0", "beta"),
                ((("--channel=latest",), {}), "v0.3.0", "latest"),
                (((), {"TAXJSON_CHANNEL": "beta"}), "v0.3.0", "beta"),
                # (its name before the channels existed)
                ((("--channel", "release"), {}), "v0.3.0", "latest")):
            with self.subTest(how=how):
                self.tearDown()
                self.setUp()
                self.upgrade(*how[0], ok=True, **how[1])
                self.assertEqual(self.default_is(), want)
                self.assertEqual(self.remembered(), channel)

    def test_a_version_goes_there_once_and_is_never_remembered(self):
        r = self.upgrade("--version", "v0.1.0", ok=True)
        self.assertEqual(self.default_is(), "v0.1.0")
        self.assertIsNone(self.remembered())
        self.assertIn("release v0.1.0 (named: the stable channel stays",
                      r.stdout)
        # The next run with nothing named follows the channel: stable.
        r = self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.remembered(), "stable")
        self.assertIn("default: v0.2.0  (was v0.1.0; channel stable)",
                      r.stdout)
        # A release where a channel is named, and TAXJSON_CHANNEL: the
        # same one move; 0.3.0 is v0.3.0; the channel stays.
        for args, env, want in (
                (("--channel", "v0.1.0"), {}, "v0.1.0"),
                (("--version", "0.3.0"), {}, "v0.3.0"),
                ((), {"TAXJSON_CHANNEL": "v0.1.0"}, "v0.1.0")):
            with self.subTest(args=args, env=env):
                r = self.upgrade(*args, ok=True, **env)
                self.assertEqual(self.default_is(), want)
                self.assertEqual(self.remembered(), "stable")
                self.assertIn("named, the channel stays stable", r.stdout)

    def test_what_is_refused_changes_nothing(self):
        for args, code, needle in (
                (("--channel", "dev"), 2, "There is no dev channel any more"),
                (("--channel", "nope"), 2, "unknown channel 'nope'"),
                (("--version", "latest"), 2, "--version takes a release"),
                (("--channel", "beta", "--version", "v0.1.0"), 2,
                 "give one"),
                (("--channel",), 2, "--channel needs a value"),
                (("--frobnicate",), 2, "unknown option"),
                # (as `tjs install v9.9.9`: refused, exit 2)
                (("--version", "v9.9.9"), 2, "There is no release v9.9.9")):
            with self.subTest(args=args):
                r = self.upgrade(*args)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)
                self.assertIn(needle, r.stderr)
                self.assertIsNone(self.default_is())
                self.assertIsNone(self.remembered())
                self.assertFalse(self.launchers.exists())
        r = self.upgrade(TAXJSON_CHANNEL="dev")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("git clone and scripts/dev-setup.sh", r.stderr)

    def test_only_an_annotated_tag_on_mains_history(self):
        self.git(self.dev, "tag", "v0.4.0")                 # lightweight
        self.git(self.dev, "checkout", "-q", "-b", "side", "v0.1.0")
        (self.dev / "f.txt").write_text("side\n")
        self.git(self.dev, "commit", "-q", "-am", "off main")
        self.git(self.dev, "tag", "-a", "v0.5.0", "-m", "off main")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0", "v0.5.0")
        for tag in ("v0.4.0", "v0.5.0"):
            with self.subTest(tag=tag):
                r = self.upgrade("--version", tag)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("not an annotated release tag on the main "
                              "branch's history", r.stderr)
                self.assertFalse((self.versions / tag).exists())
                self.assertIsNone(self.default_is())
        # latest would be v0.5.0, which is no release: refused, never the
        # next one down in its place.
        r = self.upgrade("--channel", "latest")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIsNone(self.default_is())

    def test_no_channels_json_takes_the_newest(self):
        self.git(self.dev, "rm", "-q", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "no channels yet")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.upgrade(ok=True)
        self.assertIn("names no stable release yet", r.stdout)
        self.assertEqual(self.default_is(), "v0.3.0")

    def test_help_names_the_modes_and_no_dev_channel(self):
        r = self.upgrade("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for word in ("--channel stable|beta|latest", "--version vX.Y.Z",
                     "--add", "--default", "--without-fetch"):
            self.assertIn(word, r.stdout)
        self.assertNotIn("dev", r.stdout)


class TestUpgrade(_Upgrades):

    def test_running_it_again_changes_nothing_and_mends(self):
        self.upgrade(ok=True)
        before = _tree(self.home)
        self.piplog.write_text("")
        r = self.upgrade(ok=True)
        self.assertIn("default v0.2.0 is the stable release: nothing to "
                      "upgrade", r.stdout)
        self.assertIn("v0.2.0 is installed", r.stdout)
        self.assertEqual(self.piplog.read_text(), "")
        after = _tree(self.home)
        # (the mirror's reading is the same reading: the same day)
        self.assertEqual(before, after)
        # What is gone is written again: a launcher, a copy's shims, the
        # layout's file; each said or simply mended, exit 0.
        (self.launchers / "tjs").unlink()
        for exe in (self.versions / "v0.2.0" / "bin").iterdir():
            exe.unlink()
        (self.versions / "v0.2.0" / "bin").rmdir()
        (self.versions / vs.LAYOUT_FILE).unlink()
        r = self.upgrade(ok=True)
        self.assertIn("its bin/ folder (the launcher scripts) is gone: "
                      "written again", r.stdout)
        self.assertIn("nothing to upgrade", r.stdout)
        self.assertEqual(_tree(self.home), before)
        self.assertEqual(self.runs(), "taxjson 0.2.0")
        self.assertEqual(self.piplog.read_text(), "")

    def test_the_newer_release_is_built_beside_and_the_old_copy_stays(self):
        self.upgrade(ok=True)
        old = _tree(self.versions / "v0.2.0")
        self.set_channels("v0.3.0")
        r = self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertEqual(self.runs(), "taxjson 0.3.0")
        self.assertEqual(_tree(self.versions / "v0.2.0"), old)
        out = r.stdout.splitlines()
        at = out.index("default: v0.3.0  (was v0.2.0; channel stable)")
        self.assertEqual(out[at + 1:at + 3], [
            "v0.2.0 stays installed.  Back: tjs default v0.2.0   "
            "Remove: tjs uninstall v0.2.0",
            "What the release asks of you: docs/upgrading.md.  Compare in "
            "a project: tjs compare-versions v0.2.0 v0.3.0"])
        for line in out[at:at + 3]:
            self.assertLessEqual(len(line), 110, line)
        # Back is a move of the default: nothing is built.
        self.piplog.write_text("")
        r = self.installer("--default", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.runs(), "taxjson 0.2.0")
        self.assertEqual(self.piplog.read_text(), "")

    def test_a_channel_never_goes_backwards_and_a_version_does(self):
        self.upgrade("--channel", "latest", ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        r = self.upgrade("--channel", "stable", ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertEqual(self.remembered(), "stable")
        self.assertIn("on v0.3.0, newer than stable (v0.2.0) — staying (to "
                      "go back: tjs upgrade v0.2.0)", r.stdout)
        self.assertIn("default v0.3.0 is newer than the stable release "
                      "(v0.2.0): nothing to upgrade", r.stdout)
        self.assertFalse((self.versions / "v0.2.0").exists())
        r = self.upgrade("--version", "v0.2.0", ok=True)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertIn("default: v0.2.0  (was v0.3.0; named, the channel "
                      "stays stable)", r.stdout)
        self.assertIn("v0.3.0 stays installed.", r.stdout)
        # The channel passes it again: forwards.
        self.set_channels("v0.3.0")
        self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")

    def test_a_dry_run_changes_nothing(self):
        # A machine with nothing: the release is said, nothing is made.
        r = self.upgrade(TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("channel stable → release v0.2.0", r.stdout)
        self.assertIn("v0.2.0 would be built", r.stdout)
        self.assertIn("the default would become v0.2.0 (it is not set)",
                      r.stdout)
        self.assertIn("(dry run: nothing was built or changed)", r.stdout)
        self.assertEqual(_tree(self.home), {})
        self.assertEqual(self.piplog.read_text(), "")
        # An installed one, with a newer release on its channel and
        # another channel asked for: said; nothing fetched into the
        # mirror, built, moved or remembered.
        self.upgrade(ok=True)
        self.set_channels("v0.3.0")
        before = _tree(self.home)
        self.piplog.write_text("")
        for args, said in (((), "channel stable → release v0.3.0"),
                           (("--channel", "beta"),
                            "the channel remembered would become beta (it "
                            "is stable)"),
                           (("--version", "v0.1.0"), "release v0.1.0")):
            with self.subTest(args=args):
                r = self.upgrade(*args, TAXJSON_DRY_RUN="1")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(said, r.stdout)
                self.assertIn("(dry run: nothing was built or changed)",
                              r.stdout)
                self.assertEqual(_tree(self.home), before)
                self.assertEqual(self.piplog.read_text(), "")
        # A dry run of a build of exactly one release is refused.
        r = self.installer("--add", "v0.3.0", TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_a_remote_that_cannot_be_read_changes_nothing(self):
        gone = str(self.d / "no-such-repository.git")
        r = self.upgrade(TAXJSON_REPO=gone)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Could not read the releases", r.stderr)
        # (nothing but the empty folders on the way to the versions folder)
        self.assertEqual(_tree(self.home),
                         {".local": "dir", ".local/share": "dir"})
        # Installed: the default, the copies, the mirror's reading and
        # the channel stay; the true exit code.
        self.upgrade(ok=True)
        self.set_channels("v0.3.0")
        before = _tree(self.home)
        self.origin.rename(self.d / "away.git")
        try:
            for args in ((), ("--channel", "beta"), ("--version", "v0.3.0")):
                with self.subTest(args=args):
                    r = self.upgrade(*args)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn("Could not read the releases", r.stderr)
                    self.assertEqual(_tree(self.home), before)
        finally:
            (self.d / "away.git").rename(self.origin)
        self.assertEqual(self.runs(), "taxjson 0.2.0")

    def test_the_default_that_is_not_its_release_any_more_is_said(self):
        self.upgrade(ok=True)
        (self.versions / "v0.2.0" / "f.txt").write_text("edited\n")
        r = self.upgrade(ok=True)
        self.assertIn("the default, v0.2.0, is not its release any more "
                      "(its checkout is modified", r.stdout)
        self.assertEqual(self.default_is(), "v0.2.0")
        # Going to a copy that is not its release is refused.
        self.upgrade("--version", "v0.3.0", ok=True)
        r = self.upgrade("--version", "v0.2.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is not its release any more", r.stderr)
        self.assertEqual(self.default_is(), "v0.3.0")


class TestADefaultThatIsWithdrawnAndBroken(_Upgrades):

    def test_the_channel_run_ends_on_the_channels_release(self):
        import shutil
        for gone in (("bin", "venv"), ("bin",), ("venv",),
                     ("venv/bin/tjs", "venv/bin/taxjson")):
            with self.subTest(gone=gone):
                self.tearDown()
                self.setUp()
                self.upgrade("--channel", "beta", ok=True)
                self.assertEqual(self.default_is(), "v0.3.0")
                # The maintainers withdraw v0.3.0, and the copy breaks.
                self.git(self.dev, "push", "-q", "origin",
                         ":refs/tags/v0.3.0")
                self.set_channels("v0.2.0", beta="v0.2.0")
                for name in gone:
                    path = self.versions / "v0.3.0" / name
                    shutil.rmtree(path) if path.is_dir() else path.unlink()
                self.assertIn("broken", self.runs())
                r = self.upgrade(ok=True)
                self.assertIn("it cannot be built as a copy — moving to beta "
                              "(v0.2.0)", r.stdout)
                self.assertNotIn("moved while this run worked", r.stdout)
                self.assertNotIn("nothing to upgrade", r.stdout)
                self.assertIn("default: v0.2.0  (was v0.3.0; channel beta)",
                              r.stdout)
                self.assertEqual(self.default_is(), "v0.2.0")
                self.assertEqual(self.runs(), "taxjson 0.2.0")
        # Asked to build the broken copy of the withdrawn release again:
        # it cannot be, and the way to another release is named.
        r = self.installer("--add", "v0.3.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("There is no release v0.3.0", r.stderr)
        self.assertIn("To go to another release: --version vX.Y.Z (tjs "
                      "upgrade vX.Y.Z), or a channel", r.stderr)


class TestRememberedChannel(_Upgrades):

    def remember(self, text):
        self.config.mkdir(parents=True, exist_ok=True)
        self.chfile.write_text(text)

    def test_what_an_older_installer_remembered_becomes_a_channel(self):
        for had, now, said, want in (
                ("dev\n", "latest", "was dev (the main branch", "v0.3.0"),
                ("v0.1.0\n", "stable", "was a pinned version (v0.1.0)",
                 "v0.2.0"),
                ("release\n", "latest", "", "v0.3.0"),
                ("  beta \n", "beta", "", "v0.3.0")):
            with self.subTest(had=had):
                self.tearDown()
                self.setUp()
                self.remember(had)
                r = self.upgrade(ok=True)
                self.assertEqual(self.default_is(), want)
                self.assertEqual(self.remembered(), now)
                if said:
                    # Said before anything is read or built.
                    self.assertLess(r.stdout.index(said),
                                    r.stdout.index("Prerequisites"))
                    self.assertIn(f"follows {now} from now on", r.stdout)

    def test_a_version_named_still_converts_what_was_remembered(self):
        self.remember("dev\n")
        r = self.upgrade("--version", "v0.1.0", ok=True)
        self.assertIn("was dev (the main branch", r.stdout)
        self.assertEqual(self.default_is(), "v0.1.0")
        self.assertEqual(self.remembered(), "latest")

    def test_a_file_that_names_no_channel_stops_before_anything(self):
        self.remember("nightly\n")
        r = self.upgrade()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"{self.chfile} says 'nightly', which is no channel",
                      r.stderr)
        self.assertIn("tjs upgrade stable", r.stderr)
        self.assertFalse(self.versions.exists())
        # Naming the channel is the fix: the file is written again.
        self.upgrade("--channel", "stable", ok=True)
        self.assertEqual(self.remembered(), "stable")

    def test_a_directory_in_the_files_place_is_said_and_not_written(self):
        self.chfile.mkdir(parents=True)
        r = self.upgrade(ok=True)
        self.assertIn("is a directory, not a file — the channel is not "
                      "remembered", r.stderr)
        self.assertTrue(self.chfile.is_dir())
        self.assertEqual(self.default_is(), "v0.2.0")

    def test_the_file_is_private_and_never_written_through_a_link(self):
        target = self.d / "elsewhere"
        target.write_text("keep\n")
        self.config.mkdir(parents=True)
        self.chfile.symlink_to(target)
        self.upgrade("--channel", "beta", ok=True)
        self.assertEqual(target.read_text(), "keep\n")
        self.assertFalse(self.chfile.is_symlink())
        self.assertEqual(self.remembered(), "beta")
        self.assertEqual(self.chfile.stat().st_mode & 0o777, 0o600)


class TestTheManagerOfANewInstall(_Upgrades):
    """Who runs the version commands when the release asked for has none."""

    def test_a_release_without_them_gets_the_newest_that_has_them(self):
        self.real_release("v0.5.0")
        for args, default in ((("--version", "v0.1.0"), "v0.1.0"),
                              ((), "v0.2.0")):
            with self.subTest(args=args):
                self.tearDown()
                self.setUp()
                self.real_release("v0.5.0")
                r = self.upgrade(*args, ok=True)
                self.assertEqual(self.default_is(), default)
                self.assertIn(f"{default} has no version commands",
                              r.stdout)
                self.assertIn("v0.5.0, the newest release that has them, "
                              "is installed beside it to run them.",
                              r.stdout)
                self.assertEqual(
                    (self.versions / vs.MANAGER_PTR).read_text(), "v0.5.0\n")
                self.assertEqual(
                    sorted(p.name for p in self.versions.iterdir()
                           if p.name.startswith("v")), [default, "v0.5.0"])
                # The default's `tjs` hands a version command to it, and
                # runs everything else itself.
                self.assertEqual(self.runs("tjs", "versions"),
                                 "copy v0.5.0: versions")
                self.assertEqual(self.runs("tjs", "run"),
                                 f"copy {default}: run")
                # Again: nothing more is built, nothing said about it.
                self.piplog.write_text("")
                r = self.upgrade(*args, ok=True)
                self.assertNotIn("has no version commands", r.stdout)
                self.assertEqual(self.piplog.read_text(), "")

    def test_the_release_that_has_them_is_its_own_manager(self):
        self.real_release("v0.5.0")
        r = self.upgrade("--channel", "latest", ok=True)
        self.assertIn("Upgrade later: tjs upgrade", r.stdout)
        self.assertEqual(self.default_is(), "v0.5.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        self.assertNotIn("has no version commands", r.stdout)
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()
                                if p.name.startswith("v")), ["v0.5.0"])

    def test_while_no_release_has_them_the_installer_says_who_does(self):
        # Nobody: said, with the installer's own options; the machine
        # still upgrades and switches through them.
        r = self.upgrade(ok=True)
        self.assertIn("no release of", r.stdout)
        self.assertIn("this installer", r.stdout)
        self.assertIn("--default vX.Y.Z to switch", r.stdout)
        self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        r = self.launch("versions")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Nothing was run.", r.stderr)
        self.upgrade("--version", "v0.3.0", ok=True)
        self.assertEqual(self.runs(), "taxjson 0.3.0")
        # The tjs that ran the install has them: it keeps the role, by
        # its path, said; the default's `tjs` hands the commands to it.
        r = self.upgrade(ok=True, TAXJSON_MANAGER=str(self.tjs))
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")
        self.assertIn(f"this tjs runs them for every copy:\n         "
                      f"{self.tjs}\n", r.stdout)
        r = self.launch("default")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default: v0.3.0", r.stdout)
        # A release that has them appears: its copy takes the role from
        # the path at the next upgrade, built beside the default.
        self.real_release("v0.5.0")
        r = self.upgrade(ok=True, TAXJSON_MANAGER=str(self.tjs))
        self.assertIn("v0.5.0, the newest release that has them", r.stdout)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        self.assertEqual(self.default_is(), "v0.3.0")

    def test_a_helper_copy_that_cannot_be_built_does_not_fail_the_install(self):
        # The release asked for is installed and made the default; the
        # copy that was to run the version commands could not be built
        # (what it builds is not that release): said, exit 0, and the
        # next run tries again.
        self.real_release("v0.5.0")
        r = self.upgrade(STUB_SAYS="0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.runs(), "taxjson 0.2.0")
        self.assertEqual(self.remembered(), "stable")
        self.assertFalse((self.versions / "v0.5.0").exists())
        self.assertIn("! v0.5.0 could not be built (above): the version "
                      "commands are not available yet.", r.stdout)
        self.assertIn("The installer line does upgrades meanwhile; the next "
                      "run tries v0.5.0 again.", r.stdout)
        self.assertIn("Upgrade later: run this installer line again",
                      r.stdout)
        self.assertNotIn("did not complete", r.stderr)
        self.assertEqual([p.name for p in self.versions.iterdir()
                          if "lock" in p.name], [])
        r = self.upgrade(ok=True)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")

    def test_a_dry_run_names_every_copy_it_would_build(self):
        self.real_release("v0.5.0")
        r = self.upgrade(TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 would be built:", r.stdout)
        self.assertIn("v0.5.0 would be built beside it: v0.2.0 has no version "
                      "commands, and v0.5.0 is the newest release", r.stdout)
        # The prerequisites are looked at too.
        self.assertIn("Prerequisites", r.stdout)
        r = self.upgrade(TAXJSON_DRY_RUN="1", TAXJSON_PYTHON="no-such-python")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("is not a program", r.stderr)


class TestADryRunJudgesTheReleasesAsARealRun(_Upgrades):
    """A release tag that moved, was withdrawn, or was withdrawn and made
    again elsewhere: the dry run and the real run give one verdict."""

    def both(self, *args):
        dry = self.upgrade(*args, TAXJSON_DRY_RUN="1")
        real = self.upgrade(*args)
        return dry, real

    def test_one_verdict(self):
        self.upgrade(ok=True)                       # v0.2.0, the mirror
        moved = "is not the commit this machine read before: v0.3.0"
        # Moved: tagged again on another commit.
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "again", "HEAD")
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        for r in self.both("--channel", "beta"):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(moved, r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        # Withdrawn: the remote no longer has it.
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        for r in self.both("--version", "v0.3.0"):
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("There is no release v0.3.0", r.stderr)
        # Made again elsewhere: the same refusal as a moved one.
        self.git(self.dev, "push", "-q", "origin", "v0.3.0")
        for r in self.both("--version", "v0.3.0"):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn(moved, r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
