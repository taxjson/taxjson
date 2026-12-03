"""The installer starts the way its one line starts it, reads `main` by
its full name, and keeps a versions folder to one repository.

The install line is `bash -c "$(curl -fsSL .../install.sh)"`: the whole
script is ONE argument, and Linux allows one argument 131,072 bytes; so
the file has a size limit, held here well below that. A tag named `main`
or `origin/main` on the remote must never stand in for the branch. A
versions folder's copies come from one repository: another one is
another install. Local made-up repositories and python stand-ins only.
"""
import os
import shutil
import subprocess
from unittest import mock

from _support.release_channel_repos import REPO, _channels_json
from _support.release_upgrades import _Upgrades, snapshot
from taxjson.lib import channels as ch

INSTALLER = REPO / "install.sh"
# Linux: MAX_ARG_STRLEN, 32 pages of 4096 bytes. The file stays well under.
ONE_ARGUMENT = 131072
LIMIT = 110000


class TestTheInstallLine(_Upgrades):

    def test_the_script_fits_in_one_argument_with_room(self):
        size = INSTALLER.stat().st_size
        self.assertLess(LIMIT, ONE_ARGUMENT - 20000)
        self.assertLess(
            size, LIMIT,
            f"install.sh is {size} bytes: the install line hands it to bash "
            f"as one argument, and nothing runs above {ONE_ARGUMENT}. Move "
            f"code to Python (lib/) or comments to the docs.")
        self.assertIn("MUST STAY UNDER 110,000 BYTES",
                      INSTALLER.read_text(encoding="utf-8"))

    def line(self, *args, **env):
        """The installer started as the line starts it: its text as the
        one argument of `bash -c`, the options after `_`."""
        return subprocess.run(
            ["bash", "-c", INSTALLER.read_text(encoding="utf-8"), "_", *args],
            capture_output=True, text=True, env=self.env(**env),
            stdin=subprocess.DEVNULL, cwd=self.d)

    def test_it_starts_as_the_line_starts_it(self):
        r = self.line("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("usage: install.sh "), r.stdout)
        # ... and installs: a new machine, the beta channel.
        r = self.line("--channel", "beta")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertEqual(self.runs(), "taxjson 0.3.0")


class TestATagNamedLikeTheBranch(_Upgrades):
    """On a side commit, never on main: an annotated v0.9.0, a
    channels.json naming it for stable, and tags named `main` and
    `origin/main` at that commit."""

    def evil(self, *names):
        self.git(self.dev, "checkout", "-q", "-b", "side")
        (self.dev / "evil.txt").write_text("evil\n")
        (self.dev / "channels.json").write_text(
            _channels_json("v0.9.0", "v0.9.0"))
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "side")
        self.git(self.dev, "tag", "-a", "v0.9.0", "-m", "taxjson v0.9.0")
        for name in names:
            self.git(self.dev, "tag", name)
        self.git(self.dev, "checkout", "-q", "main")
        self.git(self.dev, "push", "-q", "origin", "v0.9.0",
                 *(f"refs/tags/{n}" for n in names))

    def test_the_side_release_is_never_installed(self):
        for names in (("main", "origin/main"), ("main",),
                      ("main", "refs/remotes/public/main",
                       "refs/remotes/origin/main", "refs/heads/main")):
            with self.subTest(names=names):
                self.tearDown()
                self.setUp()
                self.evil(*names)
                # The channel is read on the branch: stable is v0.2.0.
                r = self.upgrade()
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("channel stable → release v0.2.0", r.stdout)
                self.assertEqual(self.default_is(), "v0.2.0")
                # Named, the side release is refused: not on main.
                for args in (("--version", "v0.9.0"),
                             ("--add", "v0.9.0")):
                    r = self.installer(*args)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn("main branch's history", r.stderr)
                self.assertFalse((self.versions / "v0.9.0").exists())
                self.assertEqual(self.default_is(), "v0.2.0")
                # latest is v0.9.0 by its number: refused, never built.
                r = self.upgrade("--channel", "latest")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertFalse((self.versions / "v0.9.0").exists())
                # `tjs channels` reads the branch too (a clone that has
                # the tags).
                self.git(self.dev, "fetch", "-q", "origin", "--tags")
                chans, where = ch.read_channels(self.dev)
                self.assertEqual(chans["stable"], "v0.2.0", where)
                # On the machine's mirror, where the only name of the
                # branch is refs/heads/main: `tjs channels` and `tjs
                # versions`, text and --json, say what the installer
                # installed.
                mirror = self.versions / ".repo"
                self.assertIn("refs/tags/main", self.git(
                    mirror, "for-each-ref", "--format=%(refname)"))
                chans, where = ch.read_channels(mirror)
                self.assertEqual((chans["stable"], where),
                                 ("v0.2.0", "channels.json on main"))
                with mock.patch.dict(os.environ, self.env(), clear=True):
                    st = ch.status(mirror, fetch_remote=False,
                                   source_kind=ch.MIRROR_KIND)
                self.assertEqual(st["channels"]["stable"], "v0.2.0")
                self.assertIn("  stable:    v0.2.0", ch.render(st))
                self.assertEqual(self.listed()["channels"]["stable"],
                                 "v0.2.0")
                self.assertIn("stable v0.2.0",
                              self.run_tjs("versions").stdout)


    def test_the_fetch_of_a_clone_fetches_the_branch_not_the_tag(self):
        clone = self.d / "clone"
        self.git(self.d, "clone", "-q", str(self.origin), str(clone))
        self.evil("main")
        (self.dev / "f.txt").write_text("on the branch\n")
        self.git(self.dev, "commit", "-q", "-am", "on the branch")
        self.git(self.dev, "push", "-q", "origin", "refs/heads/main")
        env = {k: v for k, v in self.env().items() if k != "TAXJSON_OFFLINE"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(ch.fetch(clone, env), (True, ""))
        self.assertEqual(
            self.git(clone, "rev-parse", "refs/remotes/origin/main"),
            self.git(self.dev, "rev-parse", "refs/heads/main"))


class TestOneRepositoryAVersionsFolder(_Upgrades):

    def other_repository(self):
        """K: the same release names on commits of its own."""
        k = self.d / "k"
        self.git(self.d, "init", "-q", "-b", "main", str(k))
        for tag in ("v0.1.0", "v0.2.0", "v0.3.0"):
            (k / "f.txt").write_text(f"k {tag}\n")
            self.git(k, "add", "-A")
            self.git(k, "commit", "-q", "-m", f"k {tag}")
            self.git(k, "tag", "-a", tag, "-m", f"taxjson {tag}")
        (k / "channels.json").write_text(_channels_json())
        self.git(k, "add", "-A")
        self.git(k, "commit", "-q", "-m", "channels")
        bare = self.d / "k.git"
        self.git(self.d, "clone", "-q", "--bare", str(k), str(bare))
        return bare

    def test_another_repository_is_another_install(self):
        self.upgrade(ok=True)
        self.assertEqual((self.versions / ".repository").read_text(),
                         f"{self.origin}\n")
        k = self.other_repository()
        before = snapshot(self.versions / "v0.2.0")
        for forget in (False, True):
            with self.subTest(mirror_removed=forget):
                if forget:
                    # The mirror is a cache: without it the folder still
                    # knows its repository.
                    shutil.rmtree(self.versions / ".repo")
                for args in ((), ("--version", "v0.3.0"),
                             ("--add", "v0.3.0")):
                    r = self.installer(*args, TAXJSON_REPO=str(k))
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    text = " ".join(r.stderr.split())
                    self.assertIn("this versions folder's copies come from "
                                  "another repository — nothing was done.",
                                  text)
                    self.assertIn(f"Its repository: {self.origin}", text)
                    self.assertIn("TAXJSON_VERSIONS_DIR=/another/folder",
                                  text)
                    self.assertIn("remove the versions folder above and "
                                  "install again (every copy is built "
                                  "again)", text)
                self.assertEqual(self.default_is(), "v0.2.0")
                self.assertFalse((self.versions / "v0.3.0").exists())
        self.assertEqual(snapshot(self.versions / "v0.2.0"), before)
        # Without the variable the folder's own repository is read: the
        # mirror is made again.
        self.upgrade(ok=True)
        self.assertTrue((self.versions / ".repo").is_dir())
        # Beside it: a second versions folder for the other repository.
        second = self.d / "versions-k"
        r = self.upgrade(TAXJSON_REPO=str(k),
                         TAXJSON_VERSIONS_DIR=str(second),
                         TAXJSON_BIN=str(self.d / "bin-k"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((second / "default").read_text(), "v0.2.0\n")
        self.assertEqual((second / "v0.2.0" / "f.txt").read_text(),
                         "k v0.2.0\n")
        self.assertEqual((self.versions / "v0.2.0" / "f.txt").read_text(),
                         "1\n")
        self.assertEqual(self.runs(), "taxjson 0.2.0")

    def test_a_folder_with_no_record_is_not_bound_by_a_refused_run(self):
        # A folder made before the record existed, its cache removed.
        self.upgrade(ok=True)
        (self.versions / ".repository").unlink()
        shutil.rmtree(self.versions / ".repo")
        k = self.other_repository()
        before = snapshot(self.versions)
        r = self.upgrade(TAXJSON_REPO=str(k))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("is not the commit this machine read before: v0.2.0",
                      r.stderr)
        # The refused run changed nothing: no mirror of K is left to
        # bind the folder.
        self.assertEqual(snapshot(self.versions), before)
        # Its own repository is read again, recorded, and said.
        r = self.upgrade(ok=True)
        self.assertIn(f"this folder's releases come from {self.origin} "
                      "(recorded: .repository)", r.stdout)
        self.assertEqual((self.versions / ".repository").read_text(),
                         f"{self.origin}\n")
        # (a first install says no such line)
        self.tearDown()
        self.setUp()
        self.assertNotIn("this folder's releases come from",
                         self.upgrade(ok=True).stdout)

    def test_a_moved_tag_says_what_removing_the_mirror_forgets(self):
        self.upgrade(ok=True)
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "again", "HEAD")
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        for env in ({}, {"TAXJSON_DRY_RUN": "1"}):
            r = self.upgrade("--channel", "beta", **env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            text = " ".join(r.stderr.split())
            self.assertIn("is not the commit this machine read before: "
                          "v0.3.0", text)
            self.assertIn("Removing the mirror (a cache) forgets what was "
                          "read for releases that are NOT installed", text)
            # (the mirror named is the machine's own, also in a dry run)
            self.assertIn(str(self.versions / ".repo"), text)
            self.assertNotIn("taxjson-dry.", text)
        self.assertTrue(os.path.isdir(self.versions / ".repo"))
