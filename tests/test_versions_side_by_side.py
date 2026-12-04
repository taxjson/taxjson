"""Several releases side by side (TJ-5594, TJ-5595): `tjs install`,
`tjs versions`, `tjs use`, `tjs uninstall` and TAXJSON_VERSION.

The installer's side-by-side path runs end to end against a local
repository with made-up release tags and a python stand-in (no venv, no
pip, no network), as tests/test_installer_fetch.py runs it; everything
else runs against fake copies: a folder in the versions folder holding
the pinned marker and a stub venv/bin/tjs that says which copy ran, with
what arguments and environment. An old release knows none of this, and
neither do the stubs: every check here works from outside the copy.
HOME is a private folder; PATH holds the test's own `tjs` and the
system's tools only.
"""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from _support.release_channel_repos import REPO
from _support.release_versions import (SHIM, SYSTEM_PATH, _Box, _COPY_TJS,
                                       _MANAGER)
from taxjson.lib import channels as ch
from taxjson.lib import versions as vs
from taxjson.lib.json_contract import SCHEMAS


# ------------------------------------------------- 1, 2: tjs install
class TestInstall(_Box):
    def test_install_builds_a_pinned_copy_and_changes_nothing_else(self):
        r = self.run_tjs("install", "v0.2.0",
                         # another install's knobs in the shell: not read
                         TAXJSON_DIR=str(self.d / "elsewhere"),
                         TAXJSON_BIN=str(self.d / "elsewhere-bin"),
                         TAXJSON_CHANNEL="beta")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copy = self.versions / "v0.2.0"
        self.assertEqual((copy / ch.PINNED_MARKER).read_text(), "v0.2.0\n")
        self.assertFalse((copy / ch.BUILDING_MARKER).exists())
        self.assertEqual(self.git(copy, "describe", "--tags",
                                  "--exact-match"), "v0.2.0")
        self.assertIn("installed side by side", r.stdout)
        self.assertIn("TAXJSON_VERSION=v0.2.0", r.stdout)
        self.assertIn("tjs compare-versions v0.2.0 default", r.stdout)
        self.assertIn("never run two versions on one", r.stdout)
        self.untouched()
        self.assertFalse((self.d / "elsewhere").exists())
        self.assertFalse((self.d / "elsewhere-bin").exists())
        # the copy's own virtualenv, from its own checkout
        self.assertIn(f"-e {copy}", self.piplog.read_text())
        self.assertEqual(vs.copy_state(copy, "v0.2.0"), ("installed", ""))
        # Its bin/: the shims and nothing else (no python, no pip), each the
        # installer's text; the manager is the tjs that ran the install
        # (no release here has the version commands).
        self.assertEqual(sorted(p.name for p in (copy / "bin").iterdir()),
                         ["taxjson", "taxjson-explain", "tjs"])
        for exe in (copy / "bin").iterdir():
            self.assertEqual(exe.read_text(), SHIM)
            self.assertTrue(os.access(exe, os.X_OK))
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")
        self.assertEqual((self.versions / vs.LAYOUT_FILE).read_text(),
                         f"{vs.MANAGER_API}\n")
        self.assertFalse((copy / ".taxjson-manager").exists())
        self.assertFalse((self.versions / ".v0.2.0.lock").exists())
        self.assertFalse((self.versions / ".state.lock").exists())
        # Cloned from the versions folder's mirror, and still a complete
        # clone of its own: its origin is the remote, it borrows no
        # objects, and it is whole without the mirror.
        mirror = self.versions / vs.MIRROR
        self.assertEqual(self.git(mirror, "rev-parse",
                                  "--is-bare-repository"), "true")
        self.assertEqual(self.git(copy, "remote", "get-url", "origin"),
                         str(self.origin))
        self.assertFalse((copy / ".git" / "objects" / "info"
                          / "alternates").exists())
        self.assertEqual(self.git(copy, "cat-file", "-t",
                                  "refs/tags/v0.2.0"), "tag")
        # Already installed: said, exit 0, nothing run again.
        self.piplog.write_text("")
        r = self.run_tjs("install", "0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is already installed side by side", r.stdout)
        self.assertEqual(self.piplog.read_text(), "")
        # The installer says the same.
        r = self.installer("--add", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already installed", r.stdout)
        # A copy is never taken for an older install to convert, whatever
        # TAXJSON_DIR says: a dry run of an upgrade names none.
        for args in (("--channel", "v0.3.0"), ("--channel", "latest"), ()):
            with self.subTest(args=args):
                r = self.installer(*args, TAXJSON_DIR=str(copy),
                                   TAXJSON_BIN=str(self.d / "b2"),
                                   TAXJSON_DRY_RUN="1")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertNotIn("older install", r.stdout)
                self.assertEqual(self.git(copy, "describe", "--tags",
                                          "--exact-match"), "v0.2.0")
        self.assertFalse((self.d / "b2").exists())
        self.untouched()
        # A second release beside it.
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([v["version"] for v in self.listed()["versions"]],
                         ["v0.3.0", "v0.2.0"])
        # Without the mirror (a cache) every copy is still its release.
        import shutil
        shutil.rmtree(mirror)
        self.git(copy, "fsck", "--no-dangling")
        st = self.listed()
        self.assertEqual([v["checkout"] for v in st["versions"]],
                         ["at-tag", "at-tag"])
        self.assertEqual(st["problems"], [])

    def test_a_channels_name_is_resolved_to_its_release_first(self):
        # stable is v0.2.0, beta and latest v0.3.0 (channels.json on main).
        r = self.run_tjs("install", "stable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stable → release v0.2.0", r.stdout)
        copy = self.versions / "v0.2.0"
        self.assertEqual(vs.copy_state(copy, "v0.2.0"), ("installed", ""))
        self.assertEqual((copy / ch.PINNED_MARKER).read_text(), "v0.2.0\n")
        self.untouched()                # no channel remembered, no link
        self.assertFalse((self.versions / vs.DEFAULT_FILE).exists())
        # Again: the name is read again, the copy is there: said, exit 0.
        self.piplog.write_text("")
        r = self.run_tjs("install", "stable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already installed", r.stdout)
        self.assertEqual(self.piplog.read_text(), "")
        for name in ("beta", "latest"):
            r = self.run_tjs("install", name)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"{name} → release v0.3.0", r.stdout)
        self.assertEqual([v["version"] for v in self.listed()["versions"]],
                         ["v0.3.0", "v0.2.0"])
        # The channel moved: the next install by name takes the new one
        # (the mirror is fetched), the copy of the old one stays.
        (self.dev / "channels.json").write_text(
            '{"stable": "v0.3.0", "beta": "v0.3.0"}\n')
        (self.dev / "f.txt").write_text("9\n")
        self.git(self.dev, "commit", "-q", "-am", "Promote, and a release")
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("latest → release v0.4.0", r.stdout)
        # Offline, or the repository unreadable: nothing is resolved from
        # the mirror's older reading.
        r = self.run_tjs("install", "stable", TAXJSON_OFFLINE="1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("TAXJSON_OFFLINE is set", r.stderr)
        # A name that is no channel of the installer's.
        r = self.run_tjs("install", "dev")
        self.assertEqual(r.returncode, 2)
        self.assertIn("is not a release", r.stderr)

    def test_a_channel_that_names_no_release_installs_nothing(self):
        # A lightweight tag, and a tag main never had: not releases.
        self.git(self.dev, "tag", "v0.8.0")
        self.git(self.dev, "push", "-q", "origin", "v0.8.0")
        (self.dev / "channels.json").write_text(
            '{"stable": "v0.8.0", "beta": "v0.3.0"}\n')
        self.git(self.dev, "commit", "-q", "-am", "Promote a non-release")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.run_tjs("install", "stable")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not an annotated release tag", r.stderr)
        self.assertIn("stable was not installed", r.stderr)
        self.assertEqual(self.listed()["versions"], [])
        # channels.json that is not what the installer accepts: refused.
        (self.dev / "channels.json").write_text('{"stable": "v0.2.0-rc1"}\n')
        self.git(self.dev, "commit", "-q", "-am", "A bad channels.json")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.run_tjs("install", "beta")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refusing to pick a release", r.stderr)
        self.assertEqual(self.listed()["versions"], [])
        self.assertFalse((self.versions / ".state.lock").exists())

    def test_a_release_tag_that_moved_stops_the_install(self):
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # The remote's v0.3.0 is another commit now than the mirror read.
        (self.dev / "f.txt").write_text("moved\n")
        self.git(self.dev, "commit", "-q", "-am", "another commit")
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "moved")
        self.git(self.dev, "push", "-q", "-f", "origin", "main", "v0.3.0")
        for run in (lambda: self.run_tjs("install", "v0.3.0"),
                    lambda: self.run_tjs("install", "latest")):
            r = run()
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("a release is never moved", r.stderr)
            self.assertFalse((self.versions / "v0.3.0").exists())
        self.assertFalse((self.versions / ".state.lock").exists())
        self.assertEqual([v["version"] for v in self.listed()["versions"]],
                         ["v0.2.0"])

    def test_another_repository_than_the_mirrors_is_refused(self):
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        other = self.d / "other.git"
        self.git(self.d, "clone", "-q", "--bare", str(self.origin),
                 str(other))
        for run in (lambda: self.run_tjs("install", "v0.3.0",
                                         TAXJSON_REPO=str(other)),
                    lambda: self.installer("--add", "v0.3.0",
                                           TAXJSON_REPO=str(other))):
            r = run()
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("this versions folder's copies come from another "
                          "repository", r.stderr)
            self.assertIn(str(self.origin), r.stderr)
            self.assertFalse((self.versions / "v0.3.0").exists())
        # Unnamed, the mirror's own remote is used: not this taxjson's
        # checkout's origin, whatever that is.
        e = self.env()
        del e["TAXJSON_REPO"]
        self.assertEqual(vs._repo_of(self.d / "nowhere", e),
                         str(self.origin))
        # Something else at the mirror's name: said, with the fix.
        import shutil
        shutil.rmtree(self.versions / vs.MIRROR)
        (self.versions / vs.MIRROR).mkdir()
        r = self.installer("--add", "v0.3.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("is not the releases mirror", r.stderr)

    def test_the_installer_never_runs_the_release_in_the_callers_folder(self):
        """TJ-5599: typed in a project, the installer asked the release it
        had just built for its version and plugins from that folder, and a
        release older than the project's `requires` refused there."""
        project = self.d / "project"
        project.mkdir()
        (project / "taxjson.toml").write_text(
            'requires_taxjson = ">=99.0.0"\n')
        log = self.d / "cwd.log"
        r = self.run_tjs("install", "v0.2.0", cwd=project,
                         STUB_CWDLOG=str(log))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ran_from = set(log.read_text().split("\n")) - {""}
        self.assertEqual(ran_from, {"/"})

    def test_no_version_names_channels_all(self):
        r = self.run_tjs("install")
        self.assertEqual(r.returncode, 2)
        self.assertIn("tjs channels all", r.stderr)
        self.assertIn("tjs install vX.Y.Z", r.stderr)
        for bad in ("dev", "release", "v1.2", "../v0.2.0", "v0.2.0/x"):
            with self.subTest(bad=bad):
                r = self.run_tjs("install", bad)
                self.assertEqual(r.returncode, 2)
                self.assertIn("is not a release", r.stderr)
        self.assertFalse(self.versions.exists())

    def test_unknown_release_is_refused_before_anything_is_cloned(self):
        r = self.run_tjs("install", "v9.9.9")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("there is no release v9.9.9", r.stderr)
        self.assertIn("tjs channels all", r.stderr)
        self.assertFalse(self.versions.exists())
        # The installer run by hand refuses it too, and leaves no folder.
        r = self.installer("--add", "v9.9.9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("There is no release v9.9.9", r.stderr)
        # (the mirror, and the folder's one repository, recorded)
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()),
                         [vs.MIRROR, vs.REPOSITORY_FILE])

    def test_a_repository_that_cannot_be_read(self):
        r = self.run_tjs("install", "v0.2.0",
                         TAXJSON_REPO=str(self.d / "no-such-repo.git"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("could not read the releases", r.stderr)
        self.assertIn("Nothing was installed", r.stderr)
        self.assertFalse(self.versions.exists())

    def test_a_failed_build_leaves_no_folder(self):
        # The package built is not the release: not marked, removed.
        r = self.run_tjs("install", "v0.2.0", STUB_SAYS="0.0.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("the package built is not v0.2.0", r.stderr)
        self.assertIn("v0.2.0 was not installed", r.stderr)
        self.assertIn("Nothing is left of it", r.stderr)
        self.assertFalse((self.versions / "v0.2.0").exists())
        self.assertEqual(self.listed()["versions"], [])
        self.untouched()

    def test_a_lock_made_for_another_python_says_which(self):
        req = self.dev / "requirements"
        req.mkdir()
        for name in ("core.txt", "build.txt", "fx.txt"):
            (req / name).write_text("# taxjson dependency lock\n"
                                    "# python: >=3.99\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "locks")
        self.git(self.dev, "tag", "-a", "v0.5.0", "-m", "taxjson v0.5.0")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        r = self.run_tjs("install", "v0.5.0", STUB_FLOOR="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("v0.5.0 needs Python >=3.99", r.stderr)
        self.assertIn("TAXJSON_PYTHON=", r.stderr)
        self.assertFalse((self.versions / "v0.5.0").exists())
        # With a Python it has wheels for, it installs from its own locks.
        r = self.run_tjs("install", "v0.5.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.piplog.read_text()
        self.assertIn(f"-r {self.versions}/v0.5.0/requirements/core.txt", log)
        self.assertIn("--require-hashes", log)

    def test_the_interpreter_named_is_used_or_the_install_stops(self):
        r = self.installer("--add", "v0.2.0",
                           TAXJSON_PYTHON=str(self.d / "no-python"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("is not a program", r.stderr)
        self.assertFalse((self.versions / "v0.2.0").exists())
        r = self.installer("--add", "v0.2.0",
                           TAXJSON_PYTHON=str(self.stub / "python3.12"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"at {self.stub}/python3.12", r.stdout)

    def test_offline_is_refused(self):
        r = self.run_tjs("install", "v0.2.0", TAXJSON_OFFLINE="1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("TAXJSON_OFFLINE is set", r.stderr)
        self.assertFalse(self.versions.exists())

    def test_a_folder_in_the_way(self):
        # A build that did not finish (a killed installer): built again.
        self.fake_copy("v0.2.0", marker=ch.BUILDING_MARKER)
        self.assertEqual(self.listed()["versions"][0]["state"], "incomplete")
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("did not finish", r.stdout)
        self.assertEqual(self.listed()["versions"][0]["state"], "installed")
        # A folder nobody marked is not ours: refused, left alone.
        other = self.versions / "v0.3.0"
        other.mkdir()
        (other / "mine.txt").write_text("x\n")
        for run in (lambda: self.run_tjs("install", "v0.3.0"),
                    lambda: self.installer("--add", "v0.3.0")):
            r = run()
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("v0.3.0", r.stderr)
            self.assertEqual((other / "mine.txt").read_text(), "x\n")
        # A link in its place too.
        link = self.versions / "v0.1.0"
        link.symlink_to(self.d / "elsewhere")
        r = self.run_tjs("install", "v0.1.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("in the way", r.stderr)
        self.assertFalse((self.d / "elsewhere").exists())

    def test_installer_side_by_side_usage(self):
        for args, needle in ((("--add",), "needs a release"),
                             (("--add", "dev"), "takes a release"),
                             (("--default",), "needs an installed"),
                             (("--default", "stable"), "takes an installed"),
                             (("--default", "v0.2.0", "--add", "v0.3.0"),
                              "give it alone"),
                             (("--add", "v0.2.0", "--channel",
                               "v0.3.0"), "without --channel")):
            with self.subTest(args=args):
                r = self.installer(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn(needle, r.stderr)
        r = self.installer("--add", "v0.2.0", TAXJSON_DRY_RUN="1")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.versions.exists())
        self.assertIn("--add", self.installer("--help").stdout)
        # The fetch choice is this copy's only: read, never remembered.
        r = self.installer("--add", "v0.2.0", "--without-fetch",
                           TAXJSON_VERSIONS_DIR=str(self.d / "vv"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.d / "vv" / "v0.2.0" / ch.PINNED_MARKER).is_file())
        self.untouched()
        self.assertFalse(self.versions.exists())

    def test_the_repository_is_where_this_install_came_from(self):
        # The running checkout's origin; TAXJSON_REPO names another.
        self.assertEqual(vs._repo_of(self.dev, {}), str(self.origin))
        self.assertEqual(vs._repo_of(self.dev, {"TAXJSON_REPO": "/x/y.git"}),
                         "/x/y.git")
        bare = self.d / "norepo"
        self.git(self.d, "init", "-q", str(bare))
        with self.assertRaises(vs.VersionsError) as cm:
            vs._repo_of(bare, {})
        self.assertIn("TAXJSON_REPO", cm.exception.details[0])
        # The installer is this taxjson's own, beside its package.
        plan = vs.install_plan("v0.2.0", self.env())
        self.assertEqual(plan["installer"], REPO / "install.sh")
        self.assertEqual(plan["dir"], self.versions / "v0.2.0")


# ------------------------------------------------------ 1, 3: versions
class TestVersions(_Box):
    def test_the_versions_folder(self):
        self.assertEqual(vs.versions_dir({}),
                         Path.home() / ".local" / "share" / "taxjson-versions")
        self.assertEqual(vs.versions_dir({"TAXJSON_VERSIONS_DIR": "/a/b"}),
                         Path("/a/b"))
        with self.assertRaises(vs.VersionsError):
            vs.versions_dir({"TAXJSON_VERSIONS_DIR": "rel/dir"})
        r = self.run_tjs("versions", TAXJSON_VERSIONS_DIR="rel/dir")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not an absolute path", r.stderr)

    def test_json_is_the_contract(self):
        self.fake_copy("v0.2.0")
        self.fake_copy("v0.10.0")
        self.fake_copy("v0.3.0", marker=None)            # not ours
        self.fake_copy("v0.4.0", launcher=False)         # damaged
        (self.versions / "notes").mkdir()                # not a version
        st = self.listed()
        self.assertEqual(st["schema_version"], SCHEMAS["versions"])
        self.assertEqual(SCHEMAS["versions"], 2)
        self.assertEqual(set(st), {
            "schema_version", "versions_dir", "in_use", "use", "override", "default",
            "dev", "running", "versions", "problems", "shell", "manager",
            "channel", "channels", "old_install", "aside"})
        self.assertEqual(st["aside"], [])
        self.assertEqual(st["versions_dir"], str(self.versions))
        self.assertEqual([(v["version"], v["state"], v["in_use"])
                          for v in st["versions"]],
                         [("v0.10.0", "installed", False),
                          ("v0.4.0", "broken", False),
                          ("v0.3.0", "foreign", False),
                          ("v0.2.0", "installed", False)])
        self.assertEqual(set(st["versions"][0]),
                         {"version", "dir", "state", "problem", "in_use",
                          "checkout", "is_default", "is_manager",
                          "channels", "withdrawn", "reissued", "remote",
                          "built"})
        self.assertEqual([v["checkout"] for v in st["versions"]],
                         ["unknown", None, None, "unknown"])
        self.assertEqual(st["versions"][0]["dir"],
                         str(self.versions / "v0.10.0"))
        # No default is set (`tjs default`), and the tjs on PATH is no
        # copy's: nothing is in use, and what PATH has is said.
        self.assertIsNone(st["in_use"])
        self.assertIsNone(st["use"])
        self.assertEqual(set(st["default"]), {
            "path", "dir", "kind", "version", "release", "commit", "branch",
            "modified", "in_use", "state"})
        self.assertEqual(st["default"], {
            "path": None, "dir": None, "kind": None, "version": None,
            "release": None, "commit": None, "branch": None,
            "modified": None, "in_use": False, "state": "unset"})
        self.assertEqual(st["shell"], {
            "path": str(self.tjs), "name": None, "kind": "other",
            "dir": None, "launcher": False, "launcher_versions_dir": None})
        self.assertEqual(st["manager"], {
            "version": None, "path": str(self.tjs), "dir": None,
            "state": "ok", "problem": None})
        self.assertIsNone(st["channel"])
        self.assertEqual(st["channels"], {
            "stable": None, "beta": None, "latest": None, "read_at": None,
            "source": None})
        self.assertIsNone(st["old_install"])
        self.assertEqual(st["running"]["dir"], str(REPO))
        self.assertEqual(len(st["problems"]), 4, st["problems"])
        self.assertIn("v0.4.0 is not usable (marked as installed, but "
                      "venv/bin/tjs is gone): tjs install v0.4.0 builds it "
                      "again in place", " ".join(st["problems"]))

    def test_the_one_in_use_is_marked(self):
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        used = self.env()
        used.update(PATH=f"{a}/bin:{used['PATH']}", TAXJSON_USE="v0.2.0",
                    TAXJSON_USE_PATH=f"{a}/bin")
        st = vs.status(used)
        self.assertEqual(st["in_use"], "v0.2.0")
        self.assertEqual(st["use"], "v0.2.0")
        self.assertEqual([v["in_use"] for v in st["versions"]], [False, True])
        self.assertFalse(st["default"]["in_use"])
        self.assertEqual(st["shell"]["name"], "v0.2.0")
        self.assertNotIn("TAXJSON_USE", " ".join(st["problems"]))
        text = vs.render(st, 100)
        # (a stub copy is no git checkout: said, not taken for the release)
        self.assertRegex(text, r"(?m)^  v0\.2\.0  not checked  ←in use$")
        self.assertRegex(text, r"(?m)^  v0\.3\.0  not checked$")
        self.assertNotRegex(text, r"(?m)^  default:.*←in use")
        # TAXJSON_USE that PATH does not agree with is said, never trusted.
        stale = self.env(TAXJSON_USE="v0.3.0")
        st = vs.status(stale)
        self.assertIsNone(st["in_use"])
        self.assertIn("TAXJSON_USE says v0.3.0", " ".join(st["problems"]))
        self.assertIn("! TAXJSON_USE says v0.3.0", vs.render(st, 0))

    def test_text_page(self):
        r = self.run_tjs("versions")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("TAXJSON VERSIONS", r.stdout)
        self.assertIn("(none — tjs install vX.Y.Z", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^  default: +none set \(tjs default "
                                   r"vX\.Y\.Z\)$")
        self.assertRegex(r.stdout, rf"(?m)^  this shell: +{self.tjs}  "
                                   r"\(other\)$")
        self.assertIn("tjs default vX.Y.Z (every shell)", r.stdout)
        self.assertIn("One project copy per version", r.stdout)
        self.assertNotIn("! ", r.stdout)

    def test_a_development_checkout(self):
        (self.dev / "venv" / "bin").mkdir(parents=True)
        exe = self.dev / "venv" / "bin" / "tjs"
        exe.write_text(_COPY_TJS)
        exe.chmod(0o755)
        st = self.listed(TAXJSON_DEV_DIR=str(self.dev))
        self.assertEqual(st["dev"]["dir"], str(self.dev))
        self.assertTrue(st["dev"]["usable"])
        self.assertEqual(st["dev"]["branch"], "main")
        self.assertFalse(st["dev"]["in_use"])
        r = self.run_tjs("versions", TAXJSON_DEV_DIR=str(self.dev))
        self.assertRegex(r.stdout, r"(?m)^  dev: +main @ [0-9a-f]+ ")

    def test_a_pinned_copy_is_no_development_checkout(self):
        copy = self.fake_copy("v0.2.0")
        (copy / "pyproject.toml").write_text("")
        (copy / "src" / "taxjson").mkdir(parents=True)
        (copy / ".git").mkdir()
        env = {"HOME": str(self.home)}
        with mock.patch.object(ch, "_package_checkout", lambda: copy):
            self.assertIsNone(ch.dev_checkout(env))
            (copy / ch.PINNED_MARKER).unlink()
            self.assertEqual(ch.dev_checkout(env), copy)


# ------------------------------------------------------------- 4: use
class TestUse(_Box):
    def test_without_the_function_it_says_both_ways_and_switches_nothing(self):
        self.fake_copy("v0.2.0")
        for args, arg in ((("use", "v0.2.0"), " v0.2.0"), (("use",), "")):
            with self.subTest(args=args):
                r = self.run_tjs(*args)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, "")
                self.assertIn("nothing was switched", r.stderr)
                self.assertIn(f'eval "$(tjs use --emit{arg})"', r.stderr)
                self.assertIn('eval "$(tjs use --init bash)"', r.stderr)
                self.assertIn("~/.bashrc", r.stderr)
        r = self.run_tjs("use", "v0.2.0", SHELL="/usr/bin/zsh")
        self.assertIn('eval "$(tjs use --init zsh)"', r.stderr)
        self.assertIn("~/.zshrc", r.stderr)
        # Nothing wrote a profile.
        self.assertEqual([p.name for p in self.home.iterdir()], [".local"])

    def test_a_version_that_is_not_installed_is_refused_never_installed(self):
        for args in (("use", "v0.3.0"), ("use", "--emit", "v0.3.0")):
            with self.subTest(args=args):
                r = self.run_tjs(*args)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, "")
                self.assertIn("v0.3.0 is not installed", r.stderr)
                self.assertIn("tjs install v0.3.0", r.stderr)
        self.assertFalse(self.versions.exists())
        self.assertEqual(self.piplog.read_text(), "")
        self.fake_copy("v0.3.0", marker=ch.BUILDING_MARKER)
        r = self.run_tjs("use", "--emit", "v0.3.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("did not finish", r.stderr)
        for bad in ("stable", "../v0.3.0"):
            r = self.run_tjs("use", "--emit", bad)
            self.assertEqual(r.returncode, 2)
            self.assertIn("is not a version", r.stderr)
        with mock.patch.object(vs, "dev_dir", lambda env: None):
            with self.assertRaises(vs.VersionsError) as cm:
                vs.resolve("dev", self.env())
        self.assertIn("no development checkout", cm.exception.text)

    def test_emit(self):
        a = self.fake_copy("v0.2.0")
        b = self.fake_copy("v0.3.0")
        base = self.env()["PATH"]
        r = self.run_tjs("use", "--emit", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], vs.EMIT_HEADER)
        self.assertEqual(lines[1], f"export PATH={a}/bin:{base}")
        self.assertEqual(lines[2], "export TAXJSON_USE=v0.2.0")
        self.assertEqual(lines[3], f"export TAXJSON_USE_PATH={a}/bin")
        self.assertIn("One project copy per version", r.stdout)
        # An earlier use is replaced, not stacked: the entry its variable
        # names. An entry no `use` recorded is the user's own: it stays.
        r = self.run_tjs("use", "--emit", "v0.3.0", PATH=f"{a}/bin:{base}",
                         TAXJSON_USE="v0.2.0", TAXJSON_USE_PATH=f"{a}/bin")
        self.assertEqual(r.stdout.splitlines()[1],
                         f"export PATH={b}/bin:{base}")
        r = self.run_tjs("use", "--emit", "v0.3.0", PATH=f"{a}/bin:{base}")
        self.assertEqual(r.stdout.splitlines()[1],
                         f"export PATH={b}/bin:{a}/bin:{base}")
        # Back to the default.
        r = self.run_tjs("use", "--emit", PATH=f"{a}/bin:{base}",
                         TAXJSON_USE="v0.2.0",
                         TAXJSON_USE_PATH=f"{a}/bin")
        self.assertEqual(r.stdout.splitlines()[1:4],
                         [f"export PATH={base}", "unset TAXJSON_USE",
                          "unset TAXJSON_USE_PATH"])
        # A PATH entry with a quote or a space is quoted, never run.
        odd = self.d / "it's here; touch pwned"
        odd.mkdir()
        r = self.run_tjs("use", "--emit", "v0.2.0", PATH=f"{odd}:{base}")
        out = subprocess.run(["bash", "-c", r.stdout + 'printf %s "$PATH"'],
                             capture_output=True, text=True, cwd=self.d)
        self.assertEqual(out.stdout, f"{a}/bin:{odd}:{base}")
        self.assertFalse((self.d / "pwned").exists())

    def _shell(self, shell, script):
        return subprocess.run([shell, "-c", script], capture_output=True,
                              text=True, env=self.env(), cwd=self.d,
                              stdin=subprocess.DEVNULL)

    def test_the_shell_function_switches_the_shell(self):
        a = self.fake_copy("v0.2.0")
        b = self.fake_copy("v0.3.0")
        base = self.env()["PATH"]
        script = "\n".join([
            'eval "$(tjs use --init bash)"',
            "tjs use v0.2.0 || echo FAILED",
            'echo "1 $TAXJSON_USE $PATH"',
            "tjs sum --json",                   # the copy's tjs, by PATH
            "tjs versions --json > one.json",   # the default's, by the function
            "tjs use 0.3.0",
            'echo "2 $TAXJSON_USE $PATH"',
            "taxjson sum",
            "tjs use v0.9.0; echo \"3 rc=$? $TAXJSON_USE\"",
            "TAXJSON_VERSION=v0.2.0 tjs sum -C x",
            "tjs use",
            'echo "4 ${TAXJSON_USE-unset} ${TAXJSON_USE_PATH-unset} $PATH"',
            "tjs use --emit v0.2.0 | sed -n 3p",
        ])
        for shell in ("bash", "sh"):
            with self.subTest(shell=shell):
                r = self._shell(shell, script)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                out = r.stdout.splitlines()
                self.assertNotIn("FAILED", r.stdout)
                self.assertIn(f"1 v0.2.0 {a}/bin:{base}", out)
                self.assertIn("copy v0.2.0: sum --json", out)
                self.assertIn(f"2 v0.3.0 {b}/bin:{base}", out)
                self.assertIn("copy v0.3.0: sum", out)
                # refused: the shell stays where it was
                self.assertIn("3 rc=2 v0.3.0", out)
                self.assertIn("v0.9.0 is not installed", r.stderr)
                # one command on another version, from inside a use: the
                # function hands it to the default tjs, which runs v0.2.0
                self.assertIn("copy v0.2.0: sum -C x", out)
                self.assertIn(f"4 unset unset {base}", out)
                self.assertIn("export TAXJSON_USE=v0.2.0", out)
                self.assertIn("this shell now runs taxjson v0.2.0", r.stderr)
                self.assertIn("runs the default taxjson again", r.stderr)
                one = json.loads((self.d / "one.json").read_text())
                self.assertEqual(one["in_use"], "v0.2.0")
                self.assertEqual(one["running"]["dir"], str(REPO))

    def test_init(self):
        r = self.run_tjs("use", "--init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("tjs() {", r.stdout)
        self.assertIn("taxjson() {", r.stdout)
        # the function runs the tjs that printed it
        self.assertIn(f'"$(TAXJSON_USE_FUNCTION=1 {self.tjs} "$' '@")"',
                      r.stdout)
        self.assertEqual(r.stdout, self.run_tjs("use", "--init", "zsh").stdout
                         .replace("--init zsh", "--init bash"))
        for shell, env in (("fish", {}), (None, {"SHELL": "/usr/bin/fish"})):
            with self.subTest(shell=shell):
                r = self.run_tjs("use", "--init", *([shell] if shell else []),
                                 **env)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, "")
                self.assertIn("TAXJSON_VERSION=vX.Y.Z", r.stderr)
        r = self.run_tjs("use", "v0.2.0", "--init")
        self.assertEqual(r.returncode, 2)
        # A side-by-side copy never becomes the function's tjs.
        copy = self.fake_copy("v0.2.0")
        (copy / "pyproject.toml").write_text("")
        self.assertEqual(
            vs.manager_exe(self.env(), str(copy / "bin" / "tjs")),
            self.tjs)
        self.assertEqual(vs.manager_exe(self.env(), str(self.tjs)), self.tjs)

    def test_use_dev(self):
        (self.dev / "venv" / "bin").mkdir(parents=True)
        (self.dev / "pyproject.toml").write_text("")
        r = self.run_tjs("use", "--emit", "dev",
                         TAXJSON_DEV_DIR=str(self.dev))
        self.assertEqual(r.returncode, 2)
        self.assertIn("has no venv/bin/tjs", r.stderr)
        exe = self.dev / "venv" / "bin" / "tjs"
        exe.write_text(_COPY_TJS)
        exe.chmod(0o755)
        base = self.env()["PATH"]
        r = self.run_tjs("use", "--emit", "dev",
                         TAXJSON_DEV_DIR=str(self.dev))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[1:4],
                         [f"export PATH={self.dev}/venv/bin:{base}",
                          "export TAXJSON_USE=dev",
                          f"export TAXJSON_USE_PATH={self.dev}/venv/bin"])
        # Its entry (outside the versions folder) is removed by the next use.
        r = self.run_tjs("use", "--emit", TAXJSON_DEV_DIR=str(self.dev),
                         PATH=f"{self.dev}/venv/bin:{base}",
                         TAXJSON_USE="dev",
                         TAXJSON_USE_PATH=f"{self.dev}/venv/bin")
        self.assertEqual(r.stdout.splitlines()[1], f"export PATH={base}")
        st = self.listed(TAXJSON_DEV_DIR=str(self.dev),
                         PATH=f"{self.dev}/venv/bin:{base}",
                         TAXJSON_USE="dev",
                         TAXJSON_USE_PATH=f"{self.dev}/venv/bin")
        self.assertEqual(st["in_use"], "dev")
        self.assertTrue(st["dev"]["in_use"])

    def test_help_warns_about_one_project_folder(self):
        r = self.run_tjs("use", "-h")
        self.assertEqual(r.returncode, 0)
        text = " ".join(r.stdout.split())
        self.assertIn("Two versions must not share one project folder", text)


# ------------------------------------------------------- 5: uninstall
class TestUninstall(_Box):
    def test_yes_deletes_the_copy(self):
        copy = self.fake_copy("v0.2.0")
        keep = self.fake_copy("v0.3.0")
        # Off a terminal it is refused without --yes.
        r = self.run_tjs("uninstall", "v0.2.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--yes", r.stderr)
        self.assertTrue(copy.is_dir())
        r = self.run_tjs("uninstall", "0.2.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 uninstalled", r.stdout)
        self.assertFalse(copy.exists())
        self.assertTrue(keep.is_dir())
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()),
                         [vs.MANAGER_PTR, "v0.3.0"])
        r = self.run_tjs("uninstall", "v0.2.0", "--yes")
        self.assertEqual(r.returncode, 2)
        self.assertIn("is not installed side by side", r.stderr)
        # A build that did not finish is ours to remove too.
        half = self.fake_copy("v0.1.0", marker=ch.BUILDING_MARKER)
        r = self.run_tjs("uninstall", "v0.1.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(half.exists())

    def test_only_a_marked_copy_inside_the_versions_folder(self):
        outside = self.d / "precious"
        outside.mkdir()
        (outside / "keep.txt").write_text("x\n")
        (outside / ch.PINNED_MARKER).write_text("v0.4.0\n")
        self.versions.mkdir(parents=True)
        for bad in ("../precious", str(outside), "v0.2.0/..", "..", ".",
                    "v0.2.0/../../precious", "stable"):
            with self.subTest(bad=bad):
                r = self.run_tjs("uninstall", bad, "--yes")
                self.assertEqual(r.returncode, 2)
                self.assertIn("is not a version", r.stderr)
        # A link out of the versions folder, marked or not.
        (self.versions / "v0.4.0").symlink_to(outside)
        r = self.run_tjs("uninstall", "v0.4.0", "--yes")
        self.assertEqual(r.returncode, 2)
        self.assertIn("symbolic link", r.stderr)
        # A folder with no marker, another version's, or a linked marker.
        plain = self.fake_copy("v0.5.0", marker=None)
        wrong = self.fake_copy("v0.6.0")
        (wrong / ch.PINNED_MARKER).write_text("v0.7.0\n")
        linked = self.fake_copy("v0.8.0", marker=None)
        (linked / ch.PINNED_MARKER).symlink_to(outside / ch.PINNED_MARKER)
        for tag in ("v0.5.0", "v0.6.0", "v0.8.0"):
            with self.subTest(tag=tag):
                r = self.run_tjs("uninstall", tag, "--yes")
                self.assertEqual(r.returncode, 2)
                self.assertIn("is not a copy `tjs install` made", r.stderr)
        for kept in (plain, wrong, linked, outside):
            self.assertTrue(kept.is_dir())
        self.assertEqual((outside / "keep.txt").read_text(), "x\n")
        # The whole versions folder a link elsewhere is the user's choice:
        # the copy is removed inside it, nothing beside it.
        real = self.d / "real-versions"
        (real / "v0.2.0" / "venv" / "bin").mkdir(parents=True)
        (real / "v0.2.0" / ch.PINNED_MARKER).write_text("v0.2.0\n")
        (real / "other.txt").write_text("x\n")
        (self.d / "vlink").symlink_to(real)
        r = self.run_tjs("uninstall", "v0.2.0", "--yes",
                         TAXJSON_VERSIONS_DIR=str(self.d / "vlink"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([p.name for p in real.iterdir()], ["other.txt"])

    def test_never_the_production_copy_or_the_one_in_use(self):
        # A production copy placed in the versions folder (TAXJSON_PROD_DIR).
        prod = self.fake_copy("v0.2.0")
        r = self.run_tjs("uninstall", "v0.2.0", "--yes",
                         TAXJSON_PROD_DIR=str(prod))
        self.assertEqual(r.returncode, 2)
        self.assertIn("production copy", r.stderr)
        base = self.env()["PATH"]
        for env in ({"TAXJSON_USE": "v0.2.0"},
                    {"PATH": f"{prod}/bin:{base}"}):
            with self.subTest(env=env):
                r = self.run_tjs("uninstall", "v0.2.0", "--yes", **env)
                self.assertEqual(r.returncode, 2)
                self.assertIn("this shell uses v0.2.0", r.stderr)
        with mock.patch.object(vs, "running_root", lambda: prod):
            with self.assertRaises(vs.VersionsError) as cm:
                vs.uninstall_check("v0.2.0", self.env())
        self.assertIn("running this command", cm.exception.text)
        self.assertTrue(prod.is_dir())

    def test_asked_on_a_terminal(self):
        from taxjson.cli import versions as cli
        copy = self.fake_copy("v0.2.0")
        args = mock.Mock(version="v0.2.0", yes=False)
        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: True)), \
                mock.patch.object(cli, "_ask_logged", lambda q: "n"):
            with self.assertRaises(SystemExit) as cm:
                cli.cmd_uninstall(args)
            self.assertIn("v0.2.0 not removed", str(cm.exception))
            self.assertTrue(copy.is_dir())
            asked = []
            with mock.patch.object(cli, "_ask_logged",
                                   lambda q: asked.append(q) or "y"), \
                    mock.patch.object(cli._out, "put", lambda *a, **k: None):
                cli.cmd_uninstall(args)
        self.assertEqual(asked, [f"Delete v0.2.0 ({copy})? [y/N] "])
        self.assertFalse(copy.exists())


# ------------------------------------------------ 6: TAXJSON_VERSION
class TestOverride(_Box):
    def test_the_copy_runs_with_the_same_arguments(self):
        copy = self.fake_copy("v0.2.0")
        base = self.env()["PATH"]
        # Before any project is read: -C names no folder, and the project
        # here is broken; the copy gets the command line as typed.
        (self.d / "taxjson.toml").write_text("not toml [\n")
        for args in (("sum", "--json"), ("-C", "no-such-folder", "run"),
                     ("--version",), (), ("sum", "--", "gains", "2024"),
                     ("no-such-command",)):
            with self.subTest(args=args):
                r = self.run_tjs(*args, TAXJSON_VERSION="v0.2.0")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout.splitlines(), [
                    f"copy v0.2.0: {' '.join(args)}",
                    # cleared on exec (no loop), marked as under `use`
                    "override=unset use=v0.2.0",
                    f"first={copy}/bin",
                    f"dev={copy}/{ch.PINNED_MARKER}"])
                self.assertEqual(r.stderr, "")
        r = self.run_tjs("sum", TAXJSON_VERSION="0.2.0")
        self.assertIn("copy v0.2.0: sum", r.stdout)
        self.assertEqual(r.stdout.count(str(copy)), 2)
        # An earlier use's entry is replaced, as `use` does.
        other = self.fake_copy("v0.3.0")
        r = self.run_tjs("sum", TAXJSON_VERSION="v0.2.0",
                         PATH=f"{other}/bin:{base}",
                         TAXJSON_USE="v0.3.0",
                         TAXJSON_USE_PATH=f"{other}/bin")
        self.assertEqual(r.stdout.splitlines()[1:3],
                         ["override=unset use=v0.2.0",
                          f"first={copy}/bin"])

    def test_not_installed_never_runs_another_version(self):
        self.fake_copy("v0.3.0", marker=None)
        self.fake_copy("v0.4.0", marker=ch.BUILDING_MARKER)
        for want, needle in (("v0.2.0", "tjs install v0.2.0"),
                             ("v0.3.0", "v0.3.0 is not installed"),
                             ("v0.4.0", "tjs install v0.4.0"),
                             ("stable", "is not a version"),
                             ("../v0.3.0", "is not a version")):
            for args in (("--version",), ("tax-logic", "--ids"), ()):
                with self.subTest(want=want, args=args):
                    r = self.run_tjs(*args, TAXJSON_VERSION=want)
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertEqual(r.stdout, "")
                    self.assertIn(f"TAXJSON_VERSION={want}", r.stderr)
                    self.assertIn(needle, r.stderr)
                    self.assertIn("Nothing was run", r.stderr)
        self.assertEqual(self.piplog.read_text(), "")

    def test_the_version_commands_ignore_it(self):
        self.fake_copy("v0.2.0")
        st = self.listed(TAXJSON_VERSION="v0.2.0")
        self.assertEqual(st["running"]["dir"], str(REPO))
        # (it is answered, and says what the variable does to the shell)
        st = self.listed(TAXJSON_VERSION="v0.9.0")
        self.assertEqual((st["in_use"], st["override"]), (None, "v0.9.0"))
        r = self.run_tjs("use", "--emit", "v0.2.0", TAXJSON_VERSION="v0.9.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_tjs("install", "v0.2.0", TAXJSON_VERSION="v0.9.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already installed", r.stdout)
        r = self.run_tjs("uninstall", "v0.2.0", "--yes",
                         TAXJSON_VERSION="v0.9.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        # Empty is unset.
        r = self.run_tjs("--version", TAXJSON_VERSION="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("taxjson "))

    def test_the_running_version_runs_in_place(self):
        copy = self.fake_copy("v0.2.0")
        env = self.env(TAXJSON_VERSION="v0.2.0")
        boom = mock.Mock(side_effect=AssertionError("exec"))
        with mock.patch.object(os, "execve", boom):
            # This taxjson IS the copy: no exec, the variable or not.
            with mock.patch.object(vs, "running_root", lambda: copy):
                self.assertIsNone(vs.override("sum", ["sum"], env))
            # The release this taxjson is, exactly, with no copy of it.
            build = {"version": "0.3.0", "release": "v0.3.0",
                     "commit": "abc1234", "modified": False}
            env3 = self.env(TAXJSON_VERSION="v0.3.0")
            with mock.patch.object(ch, "running_build", lambda: build):
                self.assertIsNone(vs.override("sum", ["sum"], env3))
            # ... but not a checkout past the tag, or modified.
            for change in ({"release": None}, {"modified": True},
                           {"modified": None}):
                with self.subTest(change=change), mock.patch.object(
                        ch, "running_build", lambda: dict(build, **change)):
                    with self.assertRaises(vs.VersionsError) as cm:
                        vs.override("sum", ["sum"], env3)
                    self.assertIn("tjs install v0.3.0",
                                  " ".join(cm.exception.details))
            boom.assert_not_called()
            # The copy installed: it is what runs.
            with self.assertRaises(AssertionError):
                vs.override("sum", ["sum"], env)
        exe, argv, new = boom.call_args.args
        self.assertEqual((exe, argv), (str(copy / "bin" / "tjs"),
                                       [str(copy / "bin" / "tjs"),
                                        "sum"]))
        self.assertNotIn("TAXJSON_VERSION", new)
        self.assertEqual(new["TAXJSON_USE"], "v0.2.0")


# ---------------------------------------------- the shims, chains, PATH
class TestShims(_Box):
    """A copy is run through its bin/ shims: nothing inside the (old)
    release is needed for TAXJSON_VERSION, the version commands or the
    release commands to be safe in a shell switched to it, and no part
    of a command line runs in another version."""

    def in_copy(self, copy, *argv, prog="tjs", timeout=60, **env):
        """A command as a shell switched to `copy` runs it (its bin/ first
        on PATH): outside the shell function, as `env`, `command`, a
        script or a nested shell would."""
        e = self.env(**env)
        e["PATH"] = f"{copy}/bin:{e['PATH']}"
        return subprocess.run([prog, *argv], capture_output=True, text=True,
                              env=e, cwd=self.d, stdin=subprocess.DEVNULL,
                              timeout=timeout)

    def test_another_version_named_is_never_this_copy(self):
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        # The copy beside it runs, by its own shim: no other taxjson is
        # asked (an old manager ignored the variable), and
        # the variable stays for its children.
        (self.versions / vs.MANAGER_PTR).write_text(f"{self.d}/gone/tjs\n")
        for spelled in ("v0.3.0", "0.3.0", " v0.3.0 ", "\tv0.3.0\n"):
            with self.subTest(spelled=spelled):
                r = self.in_copy(a, "sum", "--json", TAXJSON_VERSION=spelled)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout.splitlines()[:2],
                                 ["copy v0.3.0: sum --json",
                                  "override=v0.3.0 use=unset"])
        # ... from a script and a nested shell too.
        script = self.d / "s.sh"
        script.write_text("TAXJSON_VERSION=0.3.0 tjs sum\n"
                          "bash -c 'TAXJSON_VERSION=v0.3.0 command tjs gains'\n")
        r = self.in_copy(a, str(script), prog="sh")
        self.assertEqual([x for x in r.stdout.splitlines() if "copy" in x],
                         ["copy v0.3.0: sum", "copy v0.3.0: gains"])
        # Not installed, not a version, dev: refused, nothing run.
        for want, needle in (("v0.9.0", "tjs install v0.9.0"),
                             ("V0.3.0", "is not a version"),
                             ("v0.3", "is not a version"),
                             ("../v0.3.0", "is not a version"),
                             ("v0.3.0/../v0.3.0", "is not a version"),
                             ("stable", "is not a version"),
                             ("dev", "tjs use dev")):
            for prog in ("tjs", "taxjson", "taxjson-explain"):
                with self.subTest(want=want, prog=prog):
                    r = self.in_copy(a, "sum", prog=prog, TAXJSON_VERSION=want)
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertEqual(r.stdout, "")
                    self.assertIn(needle, r.stderr)
                    self.assertIn("Nothing was run", r.stderr)
        # Its own version: the copy runs.
        r = self.in_copy(a, "sum", TAXJSON_VERSION="0.2.0")
        self.assertEqual(r.stdout.splitlines()[0], "copy v0.2.0: sum")

    def test_a_blank_variable_is_unset(self):
        # `TAXJSON_VERSION=" "` in a switched shell ran the
        # default.
        a = self.fake_copy("v0.2.0")
        for blank in ("", " ", "  \t ", "\n"):
            for prog, said in (("tjs", "copy v0.2.0: --version"),
                               ("taxjson-explain",
                                "copy v0.2.0 taxjson-explain: --version")):
                with self.subTest(blank=blank, prog=prog):
                    r = self.in_copy(a, "--version", prog=prog,
                                     TAXJSON_VERSION=blank)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout.splitlines()[0], said)
                    self.assertEqual(r.stderr, "")

    def test_a_tool_of_the_copy(self):
        a = self.fake_copy("v0.2.0")
        r = self.in_copy(a, "x.json", prog="taxjson-explain")
        self.assertEqual(r.stdout.splitlines()[0],
                         "copy v0.2.0 taxjson-explain: x.json")
        # Another version's tool is that copy's own.
        b = self.fake_copy("v0.3.0")
        r = self.in_copy(a, "x.json", prog="taxjson-explain",
                         TAXJSON_VERSION="v0.3.0")
        self.assertEqual(r.stdout.splitlines()[0],
                         "copy v0.3.0 taxjson-explain: x.json")
        (b / "bin" / "taxjson-explain").unlink()
        r = self.in_copy(a, "x.json", prog="taxjson-explain",
                         TAXJSON_VERSION="v0.3.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("Nothing was run", r.stderr)

    def test_the_default_tools_read_the_variable(self):
        # `TAXJSON_VERSION=v taxjson-<tool>` ran the
        # default's.
        a = self.fake_copy("v0.2.0")
        tool = self.bin / "taxjson-explain"
        tool.write_text(
            "#!/bin/sh\n"
            f"exec {sys.executable} -P -c \"import sys; "
            f"sys.argv[0] = '{tool}'; "
            "from taxjson.bin._entry import taxjson_explain; "
            "taxjson_explain()\" \"$" "@\"\n")
        tool.chmod(0o755)

        def run(*argv, **env):
            return subprocess.run([str(tool), *argv], capture_output=True,
                                  text=True, env=self.env(**env), cwd=self.d,
                                  stdin=subprocess.DEVNULL)
        r = run("x.json", "--symbol", "ABC", TAXJSON_VERSION="v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[:3], [
            "copy v0.2.0 taxjson-explain: x.json --symbol ABC",
            "override=unset use=v0.2.0", f"first={a}/bin"])
        r = run("x.json", TAXJSON_VERSION="v0.9.0")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("tjs install v0.9.0", r.stderr)
        self.assertIn("Nothing was run", r.stderr)
        # A release without that tool: refused, not the default's.
        (a / "bin" / "taxjson-explain").unlink()
        r = run("x.json", TAXJSON_VERSION="v0.2.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("has no `taxjson-explain`", r.stderr)

    def manager(self):
        manager = self.d / "mgr" / "tjs"
        manager.parent.mkdir()
        manager.write_text(_MANAGER)
        manager.chmod(0o755)
        return manager

    def test_only_the_version_commands_go_to_the_manager(self):
        manager = self.manager()
        a = self.fake_copy("v0.2.0", manager=manager)
        for argv in (("install", "v0.3.0"), ("versions", "--json"),
                     ("use", "--init", "bash"), ("use", "--emit"),
                     ("uninstall", "v0.3.0"), ("-C", "x", "versions"),
                     ("--dir", "deploy", "versions"), ("default",),
                     ("default", "v0.3.0"), ("upgrade",),
                     # no tjs is left outside the copies to run these
                     ("channels", "all"), ("promote", "v0.3.0"),
                     ("compare-versions", "v0.2.0", "default")):
            with self.subTest(argv=argv):
                r = self.in_copy(a, *argv, TAXJSON_VERSION=" 0.2.0")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.splitlines()[0],
                                 f"manager: {' '.join(argv)}")
                # marked, so the manager runs that command and no other
                self.assertIn("from=unset " if argv[0] == "compare-versions"
                              else "from=v0.2.0 ", r.stdout)
        # Everything else is the copy's own, arguments as typed: the
        # release commands too (no word of a line is looked at,
        # `tjs help deploy` is not refused), with a development checkout
        # named that is none, so an old release refuses its own deploy
        # and hides its Maintainer group by itself.
        for argv in (("sum", "--json"), ("-C", "promote", "sum"), ("help",),
                     ("--version",), (), ("deploy",),
                     ("parser-check", "all"),
                     ("help", "deploy"), ("sum", "--", "deploy"),
                     ("sum", "deploy"), ("explain", "promote"),
                     ("help", "promote"), ("sum", "--account", "default"),
                     ("sum", "default"), ("help", "--", "versions")):
            with self.subTest(argv=argv):
                r = self.in_copy(a, *argv, TAXJSON_DEV_DIR=str(self.dev))
                self.assertEqual(r.stdout.splitlines(), [
                    f"copy v0.2.0: {' '.join(argv)}",
                    "override=unset use=unset", f"first={a}/bin",
                    f"dev={a}/{ch.PINNED_MARKER}"])
        # The manager gone: said, never the copy's own.
        manager.unlink()
        for argv in (("use",), ("versions",), ("install", "v0.3.0")):
            with self.subTest(argv=argv, gone=True):
                r = self.in_copy(a, *argv)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, "")
                self.assertIn("it is gone", r.stderr)
        r = self.in_copy(a, "sum")
        self.assertEqual(r.stdout.splitlines()[0], "copy v0.2.0: sum")
        # A shim outside an installed copy runs nothing.
        (a / ch.PINNED_MARKER).unlink()
        r = self.in_copy(a, "sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))

    def test_the_manager_file_names_a_real_program_or_nothing(self):
        # A manager file naming a shim spun forever; a
        # relative path ran a program of the current folder.
        a = self.fake_copy("v0.2.0")
        b = self.fake_copy("v0.3.0")
        local = self.d / "tjs"
        local.write_text(_MANAGER)
        local.chmod(0o755)
        elsewhere = self.d / "elsewhere" / "tjs"
        elsewhere.parent.mkdir()
        elsewhere.write_text(SHIM)          # a shim outside the folder
        elsewhere.chmod(0o755)
        (self.d / "elsewhere" / ch.PINNED_MARKER).write_text("v0.2.0\n")
        launcher = self.d / "launch" / "tjs"
        launcher.parent.mkdir()
        launcher.write_text(f"#!/bin/sh\n# {vs.LAUNCH_SIGN}\n"
                            f"exec {a}/bin/tjs \"$" "@\"\n")
        launcher.chmod(0o755)
        pointer = self.versions / vs.MANAGER_PTR
        for named in (f"{a}/bin/tjs", f"{b}/bin/tjs", "./tjs", "tjs",
                      str(self.d), "", f"{self.d}/no-such", str(elsewhere),
                      # the launcher runs a shim: it would spin as well
                      str(launcher),
                      # a version: only an installed copy's own program
                      "v0.9.0", "v0.3.0/../v0.3.0", "v0.3", "v0.3.0x"):
            with self.subTest(named=named):
                pointer.write_text(named + "\n")
                r = self.in_copy(a, "versions", timeout=20)
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("Nothing was run", r.stderr)
                self.assertEqual(vs.manager(self.env())["state"],
                                 "missing" if named else "unset")
        pointer.unlink()
        r = self.in_copy(a, "versions", timeout=20)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("it is gone", r.stderr)
        # A link in the pointer's place is not read.
        pointer.symlink_to(local)
        r = self.in_copy(a, "versions", timeout=20)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        pointer.unlink()
        # A version: that copy's venv/bin program, never its shim, for
        # every copy (itself too), marked as handed over.
        # (a copy whose release says it has the version commands: one
        # without that line is never handed a command)
        pointer.write_text("v0.3.0\n")
        r = self.in_copy(a, "versions", timeout=20)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is a release without the version commands", r.stderr)
        self.assertEqual(vs.manager(self.env())["state"], "missing")
        self.assertEqual(vs.manager(self.env())["problem"],
                         "its release has no version commands")
        lib = b / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True)
        (lib / "versions.py").write_text(f"MANAGER_API = {vs.MANAGER_API}\n")
        for copy in (a, b):
            r = self.in_copy(copy, "versions", "--json", timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines()[:2],
                             ["copy v0.3.0: versions --json",
                              "override=unset use=unset"])
        self.assertEqual(vs.manager(self.env()), {
            "version": "v0.3.0", "path": f"{b}/venv/bin/tjs",
            "dir": str(b), "state": "ok", "problem": None})
        pointer.write_text(f"{local}\n")
        # A shim run as a manager stops (the mark it was handed).
        r = self.in_copy(a, "sum", TAXJSON_SHIM_FROM="v0.3.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        # The installer run by hand never records a shim as the manager.
        e = self.env(TAXJSON_VERSIONS_DIR=str(self.d / "vv"))
        e["PATH"] = f"{a}/bin:{self.stub}:{SYSTEM_PATH}"
        r = subprocess.run(["bash", str(REPO / "install.sh"),
                            "--add", "v0.2.0"], capture_output=True,
                           text=True, env=e, cwd=self.d,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no manager tjs recorded", r.stdout)
        self.assertFalse((self.d / "vv" / vs.MANAGER_PTR).exists())

    def test_no_part_of_a_line_runs_in_another_version(self):
        # A shell on v0.2.0: `tjs versions sum x` ran
        # `sum` in the default.
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        for argv in (("versions", "sum", "x"), ("versions", "--", "sum"),
                     ("use", "--emit", "--", "run"),
                     ("-C", "x", "versions", "tax-logic")):
            with self.subTest(argv=argv):
                r = self.in_copy(a, *argv)
                self.assertEqual((r.returncode, r.stdout), (2, ""),
                                 r.stderr)
                self.assertIn("side-by-side copy v0.2.0", r.stderr)
                self.assertIn("run them apart", r.stderr)
                self.assertIn("Nothing was run", r.stderr)
        r = self.in_copy(a, "versions", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["in_use"], "v0.2.0")
        # A manager that is handed anything but a version command (a
        # hand-made line with the mark) runs nothing either.
        r = self.run_tjs("tax-logic", "--ids", TAXJSON_SHIM_FROM="v0.2.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        # (a) the default shell: `TAXJSON_VERSION=v0.2.0 tjs channels
        # --offline sum x` printed channels, then ran `sum` here. Every
        # line that is not one version command goes to the copy whole.
        for argv in (("parser-check", "--help"), ("deploy",),
                     ("help", "versions"), ("deploy", "--", "sum")):
            with self.subTest(argv=argv, default=True):
                r = self.run_tjs(*argv, TAXJSON_VERSION="v0.2.0")
                self.assertEqual(r.stdout.splitlines()[0],
                                 f"copy v0.2.0: {' '.join(argv)}")
        # `channels` is a version command now (the manager runs it for
        # every copy): chained with another command it is refused whole.
        for argv in (("channels", "--offline", "sum", "x"),
                     ("channels", "--", "sum"), ("default", "sum")):
            with self.subTest(argv=argv, default=True):
                r = self.run_tjs(*argv, TAXJSON_VERSION="v0.2.0")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("run them apart", r.stderr)

    def test_what_the_shim_relies_on_in_a_release(self):
        """TAXJSON_DEV_DIR naming a file: deploy, promote and channels
        refuse (exit 2), the help page hides the Maintainer group. Held
        for this tree by running it, for every release tag by its text."""
        marker = self.d / "marker"
        marker.write_text("v0.2.0\n")
        for argv in (("deploy",), ("promote", "v0.2.0"), ("channels",),
                     ("parser-check", "all")):
            with self.subTest(argv=argv):
                r = self.run_tjs(*argv, TAXJSON_DEV_DIR=str(marker))
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                # (this tree's deploy is retired: it refuses everywhere)
                self.assertIn("tjs deploy is retired" if argv == ("deploy",)
                              else "is not a git checkout", r.stderr)
        r = self.run_tjs("help", TAXJSON_DEV_DIR=str(marker))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Maintainer", r.stdout)
        tags = subprocess.run(["git", "-C", str(REPO), "tag", "-l", "v*"],
                              capture_output=True, text=True).stdout.split()
        if not tags:
            self.skipTest("no release tags in this clone")

        def show(tag, path):
            r = subprocess.run(["git", "-C", str(REPO), "show",
                                f"{tag}:{path}"], capture_output=True,
                               text=True)
            return r.stdout if r.returncode == 0 else ""
        for tag in tags:
            with self.subTest(tag=tag):
                lib = show(tag, "src/taxjson/lib/channels.py")
                cli = (show(tag, "src/taxjson/cli/maintainer.py")
                       + show(tag, "src/taxjson/cli/parser.py")
                       or show(tag, "src/taxjson/bin/taxjson_run.py"))
                body = lib.split("def dev_checkout", 1)[1].split("\ndef ")[0]
                self.assertIn('env.get("TAXJSON_DEV_DIR")', body)
                self.assertIn("if not is_checkout(p):", body)
                self.assertIn("raise ChannelsError", body)
                # read nowhere else, and each caller turns it into a
                # refusal (deploy, promote, channels) or "no" (help)
                self.assertEqual(lib.count("TAXJSON_DEV_DIR\")"), 1)
                self.assertGreaterEqual(
                    cli.count("except ch.ChannelsError"), 3)
                present = cli.split("def _dev_checkout_present", 1)[1][:500]
                self.assertIn("except ch.ChannelsError:\n        return False",
                              present)

    def test_the_profile_line_in_a_nested_shell(self):
        # An old copy first on PATH when the profile runs (a nested shell):
        # the shim hands `use --init` to the manager, the function works.
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        e = self.env(TAXJSON_USE="v0.2.0", TAXJSON_USE_PATH=f"{a}/bin")
        base = e["PATH"]
        e["PATH"] = f"{a}/bin:{base}"
        script = "\n".join([
            'eval "$(tjs use --init bash)" || echo FAILED',
            "tjs use v0.3.0", 'echo "1 $TAXJSON_USE"', "tjs sum",
            "tjs use", 'echo "2 ${TAXJSON_USE-unset} $PATH"'])
        r = subprocess.run(["bash", "-c", script], capture_output=True,
                           text=True, env=e, cwd=self.d,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout.splitlines()
        self.assertNotIn("FAILED", out)
        self.assertIn("1 v0.3.0", out)
        self.assertIn("copy v0.3.0: sum", out)
        self.assertIn(f"2 unset {base}", out)
        self.assertNotIn("command not found", r.stderr)

    def test_a_copy_without_its_shims_is_not_usable(self):
        # Made by hand, or by a build from before the shims: never run
        # through venv/bin in their place.
        a = self.fake_copy("v0.2.0", shims=False)
        row = self.listed()["versions"][0]
        self.assertEqual(row["state"], "broken")
        self.assertIn("shim", row["problem"])
        for run in (lambda: self.run_tjs("use", "--emit", "v0.2.0"),
                    lambda: self.run_tjs("sum", TAXJSON_VERSION="v0.2.0")):
            r = run()
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("v0.2.0 is not installed", r.stderr)
            self.assertIn("tjs install v0.2.0 builds it again in place",
                          r.stderr)
        self.assertTrue(a.is_dir())


class TestNotItsRelease(_Box):
    def test_a_modified_or_moved_copy_is_not_run(self):
        # `use` and the override ran it without a word.
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copy = self.versions / "v0.2.0"

        def both():
            return (self.run_tjs("use", "--emit", "v0.2.0"),
                    self.run_tjs("sum", "x", TAXJSON_VERSION="v0.2.0"))
        use, over = both()
        self.assertEqual(use.returncode, 0, use.stderr)
        self.assertNotIn("! ", use.stdout)
        self.assertEqual(over.stdout.splitlines()[0], "copy v0.2.0: sum x")
        (copy / "f.txt").write_text("edited\n")
        for r in both():
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("tracked files of its checkout are modified",
                          r.stderr)
            self.assertIn("tjs uninstall v0.2.0, then tjs install v0.2.0",
                          r.stderr)
        self.git(copy, "checkout", "-q", "--", "f.txt")
        self.git(copy, "checkout", "-q", "refs/tags/v0.1.0")
        for r in both():
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("its checkout is not at the tag", r.stderr)
        self.assertIn("Nothing was run", r.stderr)
        # git cannot read it: it runs, and `use` says it is not checked.
        self.git(copy, "checkout", "-q", "refs/tags/v0.2.0")
        (copy / ".git").rename(copy / ".git-aside")
        (copy / ".git").mkdir()
        use, over = both()
        self.assertEqual(use.returncode, 0, use.stderr)
        self.assertIn("! v0.2.0: its checkout could not be read", use.stdout)
        self.assertEqual(over.stdout.splitlines()[0], "copy v0.2.0: sum x")


class TestChains(_Box):
    def test_a_version_command_chained_with_another_is_refused(self):
        # `versions` ran, then `run` in the running
        # version.
        self.fake_copy("v0.2.0")
        (self.d / "proj").mkdir()
        for want in ("v0.2.0", "v0.9.9"):
            for argv in (("versions", "run"), ("versions", "tax-logic"),
                         ("versions", "--json", "--", "sum"),
                         ("-C", "proj", "versions", "sum"),
                         ("use", "--emit", "--", "run")):
                with self.subTest(want=want, argv=argv):
                    r = self.run_tjs(*argv, TAXJSON_VERSION=want)
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertEqual(r.stdout, "")
                    self.assertIn(f"TAXJSON_VERSION={want}", r.stderr)
                    self.assertIn("run them apart", r.stderr)
                    self.assertIn("Nothing was run", r.stderr)
        # Any other chain goes to the copy whole: no part runs here.
        r = self.run_tjs("sum", "versions", "--", "run",
                         TAXJSON_VERSION="v0.2.0")
        self.assertEqual(r.stdout.splitlines()[0],
                         "copy v0.2.0: sum versions -- run")
        r = self.run_tjs("sum", "versions", TAXJSON_VERSION="v0.9.9")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        # Without the variable a chain is a chain.
        r = self.run_tjs("versions", "--json", "--", "versions")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count('"schema_version"'), 1)
        self.assertIn("TAXJSON VERSIONS", r.stdout)
        # A -C folder named like the command is no chain.
        (self.d / "versions").mkdir()
        (self.d / "use").mkdir()
        for argv in (("-C", "versions", "versions", "--json"),
                     ("-C", "use", "versions", "--json"),
                     ("--dir=versions", "versions", "--json")):
            with self.subTest(argv=argv):
                r = self.run_tjs(*argv, TAXJSON_VERSION="v0.2.0")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('"schema_version"', r.stdout)


class TestPathRestored(_Box):
    """`use X` then `use` gives PATH back byte for byte: only
    the one entry `use` added is removed."""

    def roundtrip(self, name, path, **env):
        script = "\n".join([
            f'eval "$({self.tjs} use --emit {name})" || echo FAILED',
            'printf "mid %s|%s|%s\\n" "${TAXJSON_USE-unset}" '
            '"${TAXJSON_USE_PATH-unset}" "$PATH"',
            f'eval "$({self.tjs} use --emit {name})" || echo FAILED',
            f'eval "$({self.tjs} use --emit)" || echo FAILED',
            'printf "end %s|%s|%s\\n" "${TAXJSON_USE-unset}" '
            '"${TAXJSON_USE_PATH-unset}" "$PATH"'])
        r = subprocess.run(["/bin/bash", "-c", script], capture_output=True,
                           text=True, env=self.env(PATH=path, **env),
                           cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("FAILED", r.stdout)
        mid, end = r.stdout.splitlines()
        return mid[4:].split("|", 2), end[4:].split("|", 2)

    def test_every_version_and_every_path(self):
        a = self.fake_copy("v0.2.0")
        dev = self.dev
        (dev / "venv" / "bin").mkdir(parents=True)
        (dev / "pyproject.toml").write_text("")
        exe = dev / "venv" / "bin" / "tjs"
        exe.write_text(_COPY_TJS)
        exe.chmod(0o755)
        base = self.env()["PATH"]
        devbin, abin = f"{dev}/venv/bin", f"{a}/bin"
        paths = [base, f"{devbin}:{base}", f"{base}:{devbin}",
                 f"{devbin}:{devbin}:{base}", f"{abin}:{base}",
                 f"{base}:{abin}:{abin}", f":{base}", f"{base}:",
                 f"{base}::{devbin}:", f"{devbin}/:{base}", "/usr/bin:/bin"]
        for name, added in (("v0.2.0", abin), ("dev", devbin)):
            for path in paths:
                with self.subTest(name=name, path=path):
                    mid, end = self.roundtrip(name, path,
                                              TAXJSON_DEV_DIR=str(dev))
                    self.assertEqual(end, ["unset", "unset", path])
                    if name == "dev" and path.startswith(devbin):
                        # dev is the default already: nothing added,
                        # nothing recorded to remove.
                        self.assertEqual(mid, ["unset", "unset", path])
                    else:
                        self.assertEqual(mid, [name, added,
                                               f"{added}:{path}"])

    def test_use_dev_when_dev_is_the_default_keeps_the_default(self):
        dev = self.dev
        (dev / "venv" / "bin").mkdir(parents=True)
        (dev / "pyproject.toml").write_text("")
        exe = dev / "venv" / "bin" / "tjs"
        exe.write_text(_COPY_TJS)
        exe.chmod(0o755)
        path = f"{dev}/venv/bin:{self.env()['PATH']}"
        r = self.run_tjs("use", "--emit", "dev", PATH=path,
                         TAXJSON_DEV_DIR=str(dev))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[1:4],
                         [f"export PATH={path}", "unset TAXJSON_USE",
                          "unset TAXJSON_USE_PATH"])
        self.assertIn("nothing to switch", r.stdout)
        st = self.listed(PATH=path, TAXJSON_DEV_DIR=str(dev))
        self.assertEqual(st["shell"]["dir"], str(dev))
        self.assertEqual(st["in_use"], "dev")
        self.assertIs(st["dev"]["is_default"], False)
        self.assertEqual(vs.path_entries({"PATH": ""}), [])
        self.assertEqual(vs.clean_path({"PATH": "a::a:b", vs.USE_PATH_ENV: "a"}),
                         ["", "a", "b"])


class TestFunctionEvalsOnlySwitchCode(_Box):
    def shell(self, script, **env):
        return subprocess.run(["/bin/bash", "-c", script],
                              capture_output=True, text=True,
                              env=self.env(**env), cwd=self.d,
                              stdin=subprocess.DEVNULL)

    def test_help_and_abbreviations_are_text_never_code(self):
        # `tjs use --hel` and `--help` with another IFS were
        # eval'd ("usage:: command not found").
        self.fake_copy("v0.2.0")
        base = self.env()["PATH"]
        for line, rc, shown in (
                ("tjs use --hel", 2, ""), ("tjs use --he", 2, ""),
                ("tjs use --emi v0.2.0", 2, ""), ("tjs use --ini", 2, ""),
                ("IFS=,; tjs use --help", 0, "usage: tjs use"),
                ("IFS=' -'; tjs use -h", 0, "usage: tjs use"),
                ("IFS=u; tjs use --init bash", 0, "tjs() {"),
                ("IFS=,; tjs use --emit v0.2.0", 0, vs.EMIT_HEADER)):
            with self.subTest(line=line):
                r = self.shell('eval "$(tjs use --init bash)"\n'
                               f'{line}\necho "rc=$? path=$PATH '
                               'use=${TAXJSON_USE-unset}"')
                last = r.stdout.splitlines()[-1]
                self.assertEqual(last, f"rc={rc} path={base} use=unset")
                self.assertIn(shown, r.stdout)
                self.assertNotIn("command not found", r.stderr)
                self.assertNotIn("syntax error", r.stderr)
        # Another IFS does not stop a switch either.
        r = self.shell('eval "$(tjs use --init bash)"\nIFS=,\n'
                       'tjs use v0.2.0\necho "use=$TAXJSON_USE"')
        self.assertIn("use=v0.2.0", r.stdout)
        # Output that is not switch code is never eval'd, whatever it is:
        # the function checks the first line.
        fake = self.d / "fake" / "tjs"
        fake.parent.mkdir()
        fake.write_text("#!/bin/sh\necho 'touch pwned'\n")
        fake.chmod(0o755)
        code = vs.init_code("bash", fake)
        r = self.shell(code + "\ntjs use v0.2.0\necho \"rc=$?\"")
        self.assertEqual(r.stdout.splitlines(), ["touch pwned", "rc=0"])
        self.assertFalse((self.d / "pwned").exists())
        self.assertNotIn("$*", code)
        # The four subparsers take no abbreviation.
        r = self.run_tjs("versions", "--js")
        self.assertEqual(r.returncode, 2)
        r = self.run_tjs("uninstall", "v0.2.0", "--ye")
        self.assertEqual(r.returncode, 2)
        self.assertTrue((self.versions / "v0.2.0").is_dir())


class TestBuildLock(_Box):
    STALE = "Mon Jan  1 00:00:00 2001"

    def lock(self, tag, pid, start=None):
        """The installer's lock of `tag`, naming process `pid` as started
        at `start` (None: when it really started: a live holder)."""
        d = self.versions / f".{tag}.lock"
        d.mkdir(parents=True)
        said = (vs._proc_id(pid) if start is None
                else f"{pid} {' '.join(start.split())}")
        (d / "pid").write_text(f"{said}\n")
        return d

    def dead_pid(self):
        p = subprocess.Popen(["/bin/true"])
        p.wait()
        return p.pid

    def building(self, **env):
        """An install of v0.2.0 started and waited for until its build
        folder is there (pip then waits until `self.hold` is removed)."""
        self.hold = self.d / "pip.hold"
        self.hold.write_text("")
        first = subprocess.Popen(
            [str(self.tjs), "install", "v0.2.0"],
            env=self.env(STUB_PIP_HOLD=str(self.hold), **env), cwd=self.d,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        copy = self.versions / "v0.2.0"
        for _ in range(400):
            if (copy / ch.BUILDING_MARKER).exists():
                break
            time.sleep(0.05)
        self.assertTrue((copy / ch.BUILDING_MARKER).exists())
        return first, copy

    def test_a_second_install_is_refused_while_the_first_lives(self):
        # Both ran on one folder and both said
        # installed.
        first, copy = self.building()
        lock = self.versions / ".v0.2.0.lock"
        try:
            for run in (lambda: self.run_tjs("install", "v0.2.0"),
                        lambda: self.installer("--add", "v0.2.0")):
                r = run()
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("nother install of v0.2.0 is running", r.stderr)
                # the lock folder is named; no process is to be stopped
                self.assertIn(str(lock), r.stderr)
                self.assertNotIn("stop it", r.stderr)
                self.assertTrue((copy / ch.BUILDING_MARKER).exists(),
                                "the running build's folder is left alone")
            # ... and the running build is not uninstalled under it.
            r = self.run_tjs("uninstall", "v0.2.0", "--yes")
            self.assertEqual(r.returncode, 2)
            self.assertIn("is being installed", r.stderr)
            self.assertIn(str(lock), r.stderr)
            self.assertNotIn("stop it", r.stderr)
            # Listed as being installed, nothing to fix.
            st = self.listed()
            self.assertEqual(st["versions"][0]["state"], "installing")
            self.assertEqual(st["problems"], [])
            self.assertRegex(self.run_tjs("versions").stdout,
                             r"(?m)^  v0\.2\.0  being installed$")
            r = self.run_tjs("use", "--emit", "v0.2.0")
            self.assertEqual(r.returncode, 2)
            self.assertIn("is being installed", r.stderr)
            # Another version is not held up.
            self.assertIsNone(vs.lock_holder("v0.3.0", self.env()))
        finally:
            self.hold.unlink(missing_ok=True)
            out, _ = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 0, out)
        self.assertEqual(vs.copy_state(copy, "v0.2.0"), ("installed", ""))
        self.assertFalse(lock.exists())

    def test_a_dead_builders_lock_is_taken_over(self):
        lock = self.lock("v0.2.0", self.dead_pid(), self.STALE)
        self.fake_copy("v0.2.0", marker=ch.BUILDING_MARKER)
        self.assertIsNone(vs.lock_holder("v0.2.0", self.env()))
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("taking over its lock", r.stdout)
        self.assertFalse(lock.exists())
        self.assertEqual(self.listed()["versions"][0]["state"], "installed")
        # A lock with no readable id is a dead one too; a live one is not.
        self.lock("v0.3.0", "x", "y")
        self.assertIsNone(vs.lock_holder("v0.3.0", self.env()))
        mine = self.lock("v0.1.0", os.getpid())
        self.assertEqual(vs.lock_holder("v0.1.0", self.env()), os.getpid())
        r = self.run_tjs("install", "v0.1.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn(f"process {os.getpid()}", r.stderr)
        self.assertIn(str(mine), r.stderr)
        self.assertFalse((self.versions / "v0.1.0").exists())

    def test_a_reused_process_id_does_not_hold_the_lock(self):
        # The lock's id naming a live unrelated process held
        # it for good; bash and Python disagreed on another user's process.
        other = subprocess.Popen(["/bin/sleep", "60"])
        try:
            for pid in (other.pid, 1):
                with self.subTest(pid=pid):
                    tag = "v0.2.0" if pid == 1 else "v0.3.0"
                    lock = self.lock(tag, pid, self.STALE)
                    self.fake_copy(tag, marker=ch.BUILDING_MARKER)
                    self.assertIsNone(vs.lock_holder(tag, self.env()))
                    self.assertEqual(
                        self.listed()["versions"][-1 if pid == 1 else 0]
                        ["state"], "incomplete")
                    r = self.run_tjs("install", tag)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn("taking over its lock", r.stdout)
                    self.assertFalse(lock.exists())
            self.assertIsNone(other.poll(), "the other process was not touched")
            # The very process named, another user's too (process 1), is
            # alive for the installer and for tjs alike.
            for pid in (other.pid, 1):
                with self.subTest(pid=pid, live=True):
                    lock = self.lock("v0.1.0", pid)
                    self.assertEqual(vs.lock_holder("v0.1.0", self.env()), pid)
                    for run in (
                            lambda: self.run_tjs("install", "v0.1.0"),
                            lambda: self.installer("--add", "v0.1.0")):
                        r = run()
                        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                        self.assertIn(str(lock), r.stderr)
                    (lock / "pid").unlink()
                    lock.rmdir()
        finally:
            other.kill()
            other.wait()

    def test_one_run_only_takes_a_dead_lock_over(self):
        # Two takeovers could both win. The takeover is
        # one mkdir inside the lock: a run that finds it made stops.
        lock = self.lock("v0.2.0", self.dead_pid(), self.STALE)
        half = self.fake_copy("v0.2.0", marker=ch.BUILDING_MARKER)
        (lock / "takeover").mkdir()
        r = self.installer("--add", "v0.2.0")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("taking over the lock", r.stderr)
        self.assertIn(str(lock), r.stderr)
        self.assertTrue(half.is_dir())
        self.assertTrue((lock / "pid").is_file())
        # Uninstalling the unfinished copy takes its dead lock with it.
        r = self.run_tjs("uninstall", "v0.2.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(half.exists())
        self.assertFalse(lock.exists())
        self.assertEqual([p.name for p in self.versions.iterdir()],
                         [vs.MANAGER_PTR])

    def test_a_failed_build_removes_its_folder_only_while_it_holds_the_lock(self):
        # A failing run's cleanup removed another's build.
        first, copy = self.building(STUB_SAYS="0.0.0")
        lock = self.versions / ".v0.2.0.lock"
        try:
            # Another run took the lock over meanwhile (as a takeover does).
            (lock / "pid").write_text(f"1 {self.STALE}\n")
        finally:
            self.hold.unlink(missing_ok=True)
            out, _ = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 1, out)
        self.assertIn("the package built is not v0.2.0", out)
        self.assertNotIn("is removed", out)
        self.assertTrue(copy.is_dir(), "not this run's to remove any more")
        self.assertEqual((lock / "pid").read_text(), f"1 {self.STALE}\n")

    def test_a_build_killed_before_its_marker(self):
        # An unmarked folder `tjs install` called in the
        # way and `tjs uninstall` refused. The lock says who was making it.
        lock = self.lock("v0.2.0", self.dead_pid(), self.STALE)
        (lock / "building").write_text("v0.2.0\n")
        half = self.versions / "v0.2.0"
        (half / ".git").mkdir(parents=True)
        row = self.listed()["versions"][0]
        self.assertEqual(row["state"], "incomplete")
        self.assertIn("did not finish", row["problem"])
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("did not finish", r.stdout)
        self.assertEqual(self.listed()["versions"][0]["state"], "installed")
        self.assertFalse(lock.exists())
        # ... and uninstall takes such a folder too.
        lock = self.lock("v0.3.0", self.dead_pid(), self.STALE)
        (lock / "building").write_text("v0.3.0\n")
        (self.versions / "v0.3.0" / ".git").mkdir(parents=True)
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.versions / "v0.3.0").exists())
        self.assertFalse(lock.exists())
        # The installer itself says so before the clone makes the folder.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertLess(text.index('> "$LOCK/building"'),
                        text.index('git clone --quiet "$MIRROR" "$DIR"\n'))

    def test_a_complete_copy_is_never_removed_by_a_later_run(self):
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copy = self.versions / "v0.2.0"
        before = sorted(p.name for p in copy.iterdir())
        # A run that would fail its build stops at "already installed".
        for env in ({"STUB_SAYS": "0.0.0"}, {"STUB_FLOOR": "1"},
                    {"TAXJSON_REPO": str(self.d / "no-repo")}):
            r = self.installer("--add", "v0.2.0", **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("already installed", r.stdout)
        # A copy whose marker names another version: refused, kept.
        (copy / ch.PINNED_MARKER).write_text("v0.7.0\n")
        r = self.installer("--add", "v0.2.0", STUB_SAYS="0.0.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("is marked as v0.7.0", r.stderr)
        self.assertNotIn("is removed", r.stderr)
        self.assertEqual(sorted(p.name for p in copy.iterdir()), before)
        self.assertFalse((self.versions / ".v0.2.0.lock").exists())


class TestInstallerInputsAndCopyState(_Box):
    def test_the_installer_refuses_a_relative_versions_folder(self):
        # Built under the folder the command ran in.
        cwd = self.d / "cwd"
        cwd.mkdir()
        r = subprocess.run(
            ["bash", str(REPO / "install.sh"), "--add", "v0.2.0"],
            capture_output=True, text=True, cwd=cwd, stdin=subprocess.DEVNULL,
            env=self.env(TAXJSON_VERSIONS_DIR="relvers"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("not an absolute path", r.stderr)
        self.assertEqual(list(cwd.iterdir()), [])

    def test_a_copy_that_is_not_its_release_is_said(self):
        # The marker was trusted.
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copy = self.versions / "v0.2.0"
        st = self.listed()
        self.assertEqual(st["versions"][0]["checkout"], "at-tag")
        self.assertEqual(st["problems"], [])
        # (stable named it when the mirror was read: the install)
        self.assertEqual(st["versions"][0]["channels"], ["stable"])
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.2\.0  ←stable$")
        (copy / "f.txt").write_text("edited\n")
        st = self.listed()
        self.assertEqual(st["versions"][0]["checkout"], "modified")
        self.assertEqual(st["versions"][0]["state"], "installed")
        self.assertIn("v0.2.0: tracked files of its checkout are modified",
                      st["problems"][0])
        text = self.run_tjs("versions").stdout
        self.assertRegex(text, r"(?m)^  v0\.2\.0  modified  ←stable$")
        self.assertIn("! v0.2.0: tracked files", text)
        self.git(copy, "checkout", "-q", "--", "f.txt")
        self.git(copy, "checkout", "-q", "refs/tags/v0.1.0")
        st = self.listed()
        self.assertEqual(st["versions"][0]["checkout"], "moved")
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.2\.0  moved  ←stable$")
        # The development checkout's row says a modified tree too.
        (self.dev / "f.txt").write_text("edited\n")
        st = self.listed(TAXJSON_DEV_DIR=str(self.dev))
        self.assertIs(st["dev"]["modified"], True)
        self.assertRegex(self.run_tjs("versions",
                                      TAXJSON_DEV_DIR=str(self.dev)).stdout,
                         r"(?m)^  dev: +main @ [0-9a-f]+ \+ modified ")

    def test_the_children_get_nothing_of_the_callers_environment(self):
        # The installer got the caller's knobs of another install.
        with mock.patch.dict(os.environ, {
                "TAXJSON_DEV_DIR": "/x", "TAXJSON_PROD_DIR": "/x",
                "TAXJSON_EXTRAS": "x", "TAXJSON_PYTHON": "/x",
                "TAXJSON_WITH_FETCH": "0", "TAXJSON_VERSION": "v9.9.9",
                "PATH": "/x/bin"}):
            e = self.env()
        self.assertEqual(sorted(k for k in e if k.startswith("TAXJSON_")),
                         ["TAXJSON_REPO", "TAXJSON_WIDTH"])
        self.assertEqual(e["PATH"], f"{self.bin}:{self.stub}:{SYSTEM_PATH}")
        self.assertTrue(all(k.startswith(("GIT_", "TAXJSON_", "PYTHON"))
                            or k in ("HOME", "LANG", "PIPLOG", "SHELL", "PATH")
                            for k in e), sorted(e))


# ----------------------------------- the lock's clock, ps, the shim's variables
class TestLockClockAndShimVariables(_Box):
    def in_copy(self, copy, *argv, prog="tjs", **env):
        e = self.env(**env)
        e["PATH"] = f"{copy}/bin:{e['PATH']}"
        return subprocess.run([prog, *argv], capture_output=True, text=True,
                              env=e, cwd=self.d, stdin=subprocess.DEVNULL,
                              timeout=60)

    def test_the_lock_holds_between_time_zones(self):
        # `ps -o lstart=` is local time: a second shell in another
        # zone took a live build's lock over and uninstall deleted under it.
        self.hold = self.d / "pip.hold"
        self.hold.write_text("")
        first = subprocess.Popen(
            [str(self.tjs), "install", "v0.2.0"],
            env=self.env(STUB_PIP_HOLD=str(self.hold), TZ="AAA-13"),
            cwd=self.d,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        copy = self.versions / "v0.2.0"
        try:
            for _ in range(400):
                if (copy / ch.BUILDING_MARKER).exists():
                    break
                time.sleep(0.05)
            self.assertTrue((copy / ch.BUILDING_MARKER).exists())
            for tz in ("BBB5", "UTC0", "CCC-5:30"):
                with self.subTest(tz=tz):
                    for run in (
                            lambda: self.run_tjs("install", "v0.2.0", TZ=tz),
                            lambda: self.installer("--add", "v0.2.0",
                                                   TZ=tz)):
                        r = run()
                        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                        self.assertIn("nother install of v0.2.0 is running",
                                      r.stderr)
                    r = self.run_tjs("uninstall", "v0.2.0", "--yes", TZ=tz)
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("is being installed", r.stderr)
                    self.assertEqual(
                        self.listed(TZ=tz)["versions"][0]["state"],
                        "installing")
                    self.assertTrue((copy / ch.BUILDING_MARKER).exists())
        finally:
            self.hold.unlink(missing_ok=True)
            out, _ = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 0, out)
        self.assertEqual(vs.copy_state(copy, "v0.2.0"), ("installed", ""))
        # One identity text, whatever the zone.
        with mock.patch.dict(os.environ, {"TZ": "AAA-13"}):
            a = vs._proc_id(os.getpid())
        with mock.patch.dict(os.environ, {"TZ": "BBB5"}):
            self.assertEqual(vs._proc_id(os.getpid()), a)

    def test_a_ps_without_lstart_is_said(self):
        # Busybox ps: "ps did not name this process".
        fake = self.d / "fakeps"
        fake.mkdir()
        (fake / "ps").write_text("#!/bin/sh\nexit 1\n")
        (fake / "ps").chmod(0o755)
        r = self.installer("--add", "v0.2.0",
                           PATH=f"{fake}:{self.stub}:{SYSTEM_PATH}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("need a ps with `-o lstart=`", r.stderr)
        self.assertIn("procps", r.stderr)
        self.assertFalse((self.versions / "v0.2.0").exists())

    def test_a_leftover_shim_variable_is_named(self):
        # Every command refused, no message named the variable, one
        # advised rebuilding a good copy.
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        for argv in (("sum", "x"), ("--version",), (), ("help",)):
            with self.subTest(argv=argv):
                r = self.run_tjs(*argv, TAXJSON_SHIM_FROM="v0.2.0")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("TAXJSON_SHIM_FROM=v0.2.0 is set", r.stderr)
                self.assertIn("unset TAXJSON_SHIM_FROM", r.stderr)
                self.assertNotIn("tjs install", r.stderr)
        for prog in ("tjs", "taxjson-explain"):
            with self.subTest(prog=prog):
                r = self.in_copy(a, "q", prog=prog, TAXJSON_SHIM_FROM="v0.3.0")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("TAXJSON_SHIM_FROM=v0.3.0 is set", r.stderr)
                self.assertIn("unset TAXJSON_SHIM_FROM", r.stderr)
                self.assertNotIn("install", r.stderr)
        r = self.in_copy(a, "sum", TAXJSON_VERSION="v0.3.0",
                         TAXJSON_SHIM_HOP="v0.1.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("TAXJSON_SHIM_HOP=v0.1.0 is set", r.stderr)
        self.assertIn("unset TAXJSON_SHIM_HOP", r.stderr)
        self.assertNotIn("damaged", r.stderr)
        # It stops nothing it should not: without another version named
        # the copy runs.
        r = self.in_copy(a, "sum", TAXJSON_SHIM_HOP="v0.1.0")
        self.assertEqual(r.stdout.splitlines()[0], "copy v0.2.0: sum")

    def two_real_copies(self):
        for tag in ("v0.2.0", "v0.3.0"):
            r = self.run_tjs("install", tag)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.versions / "v0.2.0", self.versions / "v0.3.0"

    def test_the_hop_checks_the_copy_it_runs(self):
        # With a copy in use, TAXJSON_VERSION naming a modified or
        # moved sibling ran it, exit 0, without a word.
        a, b = self.two_real_copies()

        def hop(**env):
            return self.in_copy(a, "sum", "x", TAXJSON_VERSION="v0.3.0", **env)
        r = hop()
        self.assertEqual((r.stdout.splitlines()[0], r.stderr),
                         ("copy v0.3.0: sum x", ""))
        (b / "f.txt").write_text("edited\n")
        for r in (hop(), self.in_copy(a, "q", prog="taxjson-explain",
                                      TAXJSON_VERSION="v0.3.0")):
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("tracked files of its checkout are modified",
                          r.stderr)
            self.assertIn("tjs uninstall v0.3.0, then tjs install v0.3.0",
                          r.stderr)
            self.assertIn("Nothing was run", r.stderr)
        self.git(b, "checkout", "-q", "--", "f.txt")
        self.git(b, "checkout", "-q", "refs/tags/v0.1.0")
        r = hop()
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("its checkout is not at the tag", r.stderr)
        self.git(b, "checkout", "-q", "refs/tags/v0.3.0")
        # GIT_DIR and the like of the caller (a git hook) do not
        # make a good copy read as moved, by the shim or by tjs.
        hook = {"GIT_DIR": str(self.dev / ".git"),
                "GIT_WORK_TREE": str(self.dev),
                "GIT_INDEX_FILE": str(self.dev / ".git" / "index")}
        r = hop(**hook)
        self.assertEqual((r.stdout.splitlines()[0], r.stderr),
                         ("copy v0.3.0: sum x", ""))
        r = self.run_tjs("sum", "x", TAXJSON_VERSION="v0.3.0", **hook)
        self.assertEqual(r.stdout.splitlines()[0], "copy v0.3.0: sum x")
        self.assertEqual([v["checkout"] for v in
                          self.listed(**hook)["versions"]],
                         ["at-tag", "at-tag"])
        # git cannot read it: it runs, with no note (the command's output
        # is the contract); `tjs versions` and `tjs use` say it.
        (b / ".git").rename(b / ".git-aside")
        (b / ".git").mkdir()
        r = hop()
        self.assertEqual((r.stdout.splitlines()[0], r.stderr),
                         ("copy v0.3.0: sum x", ""))
        self.assertEqual(self.listed()["versions"][0]["checkout"], "unknown")

    def test_an_exported_version_is_said_by_use_and_versions(self):
        # `tjs use v0.2.0` said "this shell now runs v0.2.0" and
        # `tjs versions` marked it, while every command ran v0.3.0.
        a = self.fake_copy("v0.2.0")
        self.fake_copy("v0.3.0")
        line = ("TAXJSON_VERSION=v0.3.0 is set: every tjs command in this "
                "shell runs that version until it is unset")
        for argv in (("use", "--emit", "v0.2.0"), ("use", "--emit")):
            with self.subTest(argv=argv):
                r = self.run_tjs(*argv, TAXJSON_VERSION="v0.3.0")
                self.assertEqual(r.returncode, 0, r.stderr)
                said = [x for x in r.stdout.splitlines() if "printf" in x]
                # right beside the switch's own line
                self.assertIn("this shell", said[-2])
                self.assertIn(f"! {line}", said[-1])
        r = self.run_tjs("use", "--emit", "v0.2.0")
        self.assertNotIn("TAXJSON_VERSION", r.stdout)
        # `tjs versions`, from the default and through the copy in use.
        e = {"TAXJSON_VERSION": "v0.3.0", "TAXJSON_USE": "v0.2.0",
             "TAXJSON_USE_PATH": f"{a}/bin"}
        for r in (self.in_copy(a, "versions", "--json", **e),
                  self.run_tjs("versions", "--json", TAXJSON_VERSION="v0.3.0")):
            st = json.loads(r.stdout)
            self.assertEqual((st["override"], st["in_use"]),
                             ("v0.3.0", "v0.3.0"))
            self.assertEqual([v["in_use"] for v in st["versions"]],
                             [True, False])
            self.assertIn(line, " ".join(st["problems"]))
        text = self.in_copy(a, "versions", **e).stdout
        self.assertIn(f"! {line}", " ".join(text.split()))
        self.assertRegex(text, r"(?m)^  v0\.3\.0  not checked  ←in use$")
        self.assertRegex(text, r"(?m)^  v0\.2\.0  not checked$")
        # Not set: the key is null and PATH decides, as before.
        st = json.loads(self.in_copy(a, "versions", "--json").stdout)
        self.assertEqual((st["override"], st["in_use"]), (None, "v0.2.0"))
        # A version that is not installed: nothing is in use, said.
        st = self.listed(TAXJSON_VERSION="v0.9.0")
        self.assertEqual((st["override"], st["in_use"]), ("v0.9.0", None))
        self.assertFalse(st["default"]["in_use"])

    def test_the_manager_gets_the_users_own_dev_checkout(self):
        # A child of a copy's process that ran a version command
        # handed the shim's marker file to the manager as TAXJSON_DEV_DIR.
        manager = self.d / "mgr" / "tjs"
        manager.parent.mkdir()
        manager.write_text(_MANAGER)
        manager.chmod(0o755)
        a = self.fake_copy("v0.2.0", manager=manager)
        b = self.fake_copy("v0.3.0", manager=manager)
        mark = f"{a}/{ch.PINNED_MARKER}"
        for env, want in (
                ({"TAXJSON_DEV_DIR": "/u/dev"}, "/u/dev"),
                ({}, "unset"),
                # a child of the copy's process: the marker, the saved one
                ({"TAXJSON_DEV_DIR": mark, "TAXJSON_SHIM_DEV_DIR": "/u/dev"},
                 "/u/dev"),
                ({"TAXJSON_DEV_DIR": mark, "TAXJSON_SHIM_DEV_DIR": ""},
                 "unset"),
                ({"TAXJSON_DEV_DIR": mark}, "unset"),
                # the child set its own since: a stale save is not used
                ({"TAXJSON_DEV_DIR": "/u/new",
                  "TAXJSON_SHIM_DEV_DIR": "/u/dev"}, "/u/new")):
            with self.subTest(env=env):
                r = self.in_copy(a, "versions", **env)
                self.assertEqual(r.stdout.splitlines()[2],
                                 f"dev={want} saved=unset")
        # Across a hop too: v0.3.0's program (told of ITS marker) starts
        # `tjs versions`; the manager gets the user's value.
        child = b / "venv" / "bin" / "tjs"
        child.write_text('#!/bin/sh\necho "in $TAXJSON_DEV_DIR"\n'
                         'exec tjs versions\n')
        r = self.in_copy(a, "sum", TAXJSON_VERSION="v0.3.0",
                         TAXJSON_DEV_DIR="/u/dev")
        # (handed on by the shim that was started, v0.2.0's on PATH: a
        # version command is looked for before TAXJSON_VERSION is read)
        self.assertEqual(r.stdout.splitlines(), [
            f"in {b}/{ch.PINNED_MARKER}", "manager: versions",
            "from=v0.2.0 override=v0.3.0", "dev=/u/dev saved=unset"])

if __name__ == "__main__":
    unittest.main()
