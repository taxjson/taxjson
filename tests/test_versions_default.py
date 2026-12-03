"""The default and the manager of the installed releases: `tjs default`
(the launchers, the default's file), the versions folder's lock and
layout number, and the manager (who runs the version commands for every
copy). The fixtures: tests/_support/release_versions.py.
"""

import json
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from _support.release_channel_repos import REPO
from _support.release_versions import (SHIM, SYSTEM_PATH, _Installed,
                                       _MANAGER)
from taxjson.lib import channels as ch
from taxjson.lib import versions as vs
from taxjson.lib.json_contract import SCHEMAS


class TestDefault(_Installed):
    def test_default_makes_an_installed_copy_what_every_shell_runs(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        # None set yet: said, exit 1; nothing was written.
        r = self.default()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no default is set", r.stderr)
        self.assertIn("tjs default vX.Y.Z", r.stderr)
        r = self.default("--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout), {
            "schema_version": SCHEMAS["default"], "default": None,
            "dir": None, "state": "unset", "previous": None})
        self.assertFalse(self.pointer.exists())
        self.assertFalse(self.launchers.exists())
        r = self.default("0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[:2], [
            "default: v0.2.0",
            "Every shell runs v0.2.0 from the next command on."])
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        # The launchers: two scripts (no links), the same text, naming
        # the versions folder; nothing else in ~/.local/bin.
        self.assertEqual(sorted(p.name for p in self.launchers.iterdir()),
                         ["taxjson", "tjs"])
        for exe in self.launchers.iterdir():
            self.assertFalse(exe.is_symlink())
            self.assertTrue(os.access(exe, os.X_OK))
            self.assertIn(vs.LAUNCH_SIGN, exe.read_text())
            self.assertIn(f"versions='{self.versions}'", exe.read_text())
            self.assertTrue(vs.is_launcher(exe))
        self.assertEqual((self.versions / vs.LAUNCHERS_FILE).read_text(),
                         f"{self.launchers}\n")
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()
                                if p.name.endswith((".lock", ".new"))
                                or ".new." in p.name), [])
        # They run the default copy, through its shim, arguments as typed.
        for name in ("tjs", "taxjson"):
            r = self.launch("sum", "a b", "--json", name=name)
            self.assertEqual((r.returncode, r.stdout),
                             (0, "copy v0.2.0: sum a b --json\n"), r.stderr)
        r = self.default()
        self.assertEqual((r.returncode, r.stdout),
                         (0, f"default: v0.2.0  ({a})\n"), r.stderr)
        # Moved: the old one is named, with the way back; the launchers
        # are not written again.
        before = [(p, p.stat().st_ino) for p in self.launchers.iterdir()]
        r = self.default("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[:2], [
            "default: v0.3.0  (was v0.2.0)",
            "Every shell runs v0.3.0 from the next command on. "
            "Back: tjs default v0.2.0"])
        self.assertEqual([(p, p.stat().st_ino) for p in
                          self.launchers.iterdir()], before)
        self.assertEqual(self.launch("sum").stdout, "copy v0.3.0: sum\n")
        self.assertTrue(a.is_dir(), "the old default stays installed")
        # Already the default: said, exit 0.
        r = self.default("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.3.0 is already the default", r.stdout)
        # --json: the document, nothing else on stdout.
        r = self.default("v0.2.0", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout), {
            "schema_version": SCHEMAS["default"], "default": "v0.2.0",
            "dir": str(a), "state": "ok", "previous": "v0.3.0"})
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        # Nothing else was touched: no channel remembered, no old-layout
        # folder, the test's own tjs as it was.
        self.assertFalse((self.config / "channel").exists())
        self.assertFalse((self.home / ".local" / "share" / "taxjson").exists())
        self.assertFalse(self.tjs.is_symlink())

    def test_versions_lists_the_default_and_what_this_shell_runs(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        path = f"{self.launchers}:{self.env()['PATH']}"
        st = self.listed(PATH=path)
        self.assertEqual(st["default"], {
            "path": f"{b}/bin/tjs", "dir": str(b), "kind": "copy",
            "version": "v0.3.0", "release": "v0.3.0", "commit": None,
            "branch": None, "modified": False, "in_use": True,
            "state": "ok"})
        self.assertEqual(st["in_use"], "v0.3.0")
        self.assertEqual(st["shell"], {
            "path": f"{self.launchers}/tjs", "name": "v0.3.0",
            "kind": "copy", "dir": str(b), "launcher": True,
            "launcher_versions_dir": str(self.versions)})
        self.assertEqual([(v["version"], v["is_default"], v["in_use"],
                           v["channels"]) for v in st["versions"]],
                         [("v0.3.0", True, True, ["beta", "latest"]),
                          ("v0.2.0", False, False, ["stable"])])
        self.assertEqual(st["channels"]["stable"], "v0.2.0")
        self.assertEqual(st["channels"]["latest"], "v0.3.0")
        self.assertEqual(st["channels"]["source"], str(self.origin))
        self.assertRegex(st["channels"]["read_at"], r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(st["problems"], [])
        text = self.run_tjs("versions", PATH=path, TAXJSON_WIDTH="100").stdout
        self.assertRegex(text, r"(?m)^  default: +v0\.3\.0$")
        self.assertRegex(text, r"(?m)^  v0\.3\.0  default  ←in use  ←beta  "
                               r"←latest$")
        self.assertRegex(text, r"(?m)^  v0\.2\.0  ←stable$")
        self.assertNotIn("this shell:", text)
        # (a line that holds a folder's path aside: one word, as long as
        # the temporary folder's or the checkout's name)
        self.assertLessEqual(max(len(ln) for ln in text.splitlines()
                                 if str(REPO) not in ln
                                 and str(self.d) not in ln), 100)
        # A shell switched to the other copy: the default is not in use.
        used = dict(self.env(), PATH=f"{a}/bin:{path}", TAXJSON_USE="v0.2.0",
                    TAXJSON_USE_PATH=f"{a}/bin")
        st = vs.status(used)
        self.assertEqual((st["in_use"], st["default"]["in_use"]),
                         ("v0.2.0", False))
        self.assertEqual([(v["is_default"], v["in_use"])
                          for v in st["versions"]],
                         [(True, False), (False, True)])
        # A PATH whose tjs is not the launcher: this shell does not run
        # the default, said.
        st = self.listed()
        self.assertIsNone(st["in_use"])
        self.assertIn("this shell does not run the default (v0.3.0)",
                      " ".join(st["problems"]))
        # The channels come from the mirror as last read: never the
        # network, and none without it.
        import shutil
        shutil.rmtree(self.versions / vs.MIRROR)
        st = self.listed(PATH=path, TAXJSON_OFFLINE="1")
        self.assertEqual(st["channels"]["stable"], None)
        self.assertEqual(st["versions"][0]["channels"], [])
        # `default` as compare-versions names it: the default's copy.
        from taxjson.lib import compare_versions as cv
        exe, bindir, use, _inst = cv._default_side(dict(self.env(), PATH=path))
        self.assertEqual((exe, bindir, use),
                         (b / "bin" / "tjs", b / "bin", "v0.3.0"))

    def test_only_an_installed_copy_that_is_still_its_release(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        (b / "f.txt").write_text("edited\n")
        half = self.fake_copy("v0.1.0", marker=ch.BUILDING_MARKER,
                              manager=False)
        for name, needle in (("v0.9.9", "v0.9.9 is not installed"),
                             ("v0.3.0", "tracked files of its checkout are "
                                        "modified"),
                             ("v0.1.0", "v0.1.0 is not installed"),
                             ("dev", "never the development checkout"),
                             ("stable", "is not a version"),
                             ("latest", "is not a version"),
                             (str(a), "is not a version"),
                             ("../v0.2.0", "is not a version")):
            with self.subTest(name=name):
                r = self.default(name)
                self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                self.assertIn(needle, r.stderr)
                self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertTrue(half.is_dir())
        self.git(b, "checkout", "-q", "--", "f.txt")
        self.git(b, "checkout", "-q", "refs/tags/v0.1.0")
        r = self.default("v0.3.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("its checkout is not at the tag", r.stderr)
        # The installer checks again by itself (run by hand, or a copy
        # changed between the two looks).
        for tag, needle in (("v0.3.0", "its checkout is not at the tag"),
                            ("v0.9.9", "v0.9.9 is not installed"),
                            ("v0.1.0", "v0.1.0 is not installed")):
            r = self.installer("--default", tag)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(needle, r.stderr)
            self.assertIn("the default was not changed", r.stderr)
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertFalse((self.versions / ".state.lock").exists())
        # A shell switched to another version is told it keeps it.
        self.git(b, "checkout", "-q", "refs/tags/v0.3.0")
        r = self.default("v0.3.0", TAXJSON_USE="v0.2.0",
                         TAXJSON_VERSION="v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("! this shell is switched to v0.2.0 (tjs use)",
                      r.stdout)
        self.assertIn("! TAXJSON_VERSION=v0.2.0 is set", r.stdout)

    def test_the_launcher_is_written_only_over_nothing_or_a_launcher(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.launchers.mkdir(parents=True)
        other = self.d / "another-program"
        other.write_text("#!/bin/sh\necho another\n")
        other.chmod(0o755)
        mine = "is not taxjson's launcher"
        for name, plant, why in (
                ("tjs", lambda f: f.write_text("#!/bin/sh\necho mine\n"),
                 mine),
                ("taxjson", lambda f: f.symlink_to(other), mine),
                # (an older install's link: `tjs upgrade` converts that
                # install; it is never replaced here)
                ("tjs", lambda f: f.symlink_to(
                    self.home / ".local/share/taxjson/venv/bin/tjs"),
                 "is the link of an install of the layout before the "
                 "copies"),
                ("taxjson", lambda f: f.mkdir(), mine)):
            with self.subTest(name=name):
                f = self.launchers / name
                plant(f)
                r = self.default("v0.2.0")
                self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                self.assertIn(f"{f} {why}", r.stderr)
                if why != mine:
                    self.assertIn("`tjs upgrade` converts it", r.stderr)
                self.assertIn("the default was not changed", r.stderr)
                self.assertFalse(self.pointer.exists())
                self.assertEqual([p.name for p in self.launchers.iterdir()],
                                 [name])
                if f.is_dir() and not f.is_symlink():
                    f.rmdir()
                else:
                    f.unlink()
        self.assertEqual(other.read_text(), "#!/bin/sh\necho another\n")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        # A launcher that was edited is still a launcher: written again.
        tjs = self.launchers / "tjs"
        good = tjs.read_text()
        tjs.write_text(good + "# edited\n")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        self.assertEqual(tjs.read_text(), good)
        # TAXJSON_BIN of the shell is not read by `tjs default`; the
        # installer by hand takes it, and remembers the folder.
        r = self.default("v0.2.0", TAXJSON_BIN=str(self.d / "elsewhere"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.d / "elsewhere").exists())
        r = self.installer("--default", "v0.3.0",
                           TAXJSON_BIN=str(self.d / "mybin"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("is not on your PATH", r.stdout)
        self.assertTrue(vs.is_launcher(self.d / "mybin" / "tjs"))
        self.assertEqual(vs.launcher_dir(self.env()), self.d / "mybin")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.assertEqual(subprocess.run(
            [str(self.d / "mybin" / "tjs"), "sum"], capture_output=True,
            text=True, env=self.env()).stdout, "copy v0.2.0: sum\n")

    def test_a_copy_git_cannot_read_is_the_default_unchecked_and_said(self):
        self.fake_copy("v0.2.0")            # a stub: no git checkout
        r = self.default("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default: v0.2.0", r.stdout)
        self.assertIn("! v0.2.0: its checkout could not be read (git): not "
                      "checked against the tag", r.stdout)
        self.assertEqual(self.launch("sum").stdout.splitlines()[0],
                         "copy v0.2.0: sum")

    def test_a_versions_folder_with_a_quote_in_its_name(self):
        vdir = self.d / "it's here" / "versions"
        r = self.run_tjs("install", "v0.2.0", TAXJSON_VERSIONS_DIR=str(vdir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.default("v0.2.0", TAXJSON_VERSIONS_DIR=str(vdir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")

    def test_the_default_runs_as_a_copy_under_use_does(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        # TAXJSON_VERSION names another installed copy: that one runs,
        # whatever release the default is (an old one knows no such
        # variable: its shim does).
        r = self.launch("sum", TAXJSON_VERSION="v0.3.0")
        self.assertEqual((r.returncode, r.stdout),
                         (0, "copy v0.3.0: sum\n"), r.stderr)
        r = self.launch("sum", TAXJSON_VERSION="v0.9.9")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is not installed beside this copy", r.stderr)
        # The version commands go to the manager (here the test's tjs).
        r = self.launch("versions", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["in_use"], "v0.2.0")
        r = self.launch("default", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launch("sum").stdout, "copy v0.3.0: sum\n")
        # tjs use, then tjs use alone: back on the launcher, the default.
        e = self.env()
        e["PATH"] = f"{self.launchers}:{e['PATH']}"
        script = (f'eval "$({self.tjs} use --init bash)"\n'
                  "tjs use v0.2.0 2>/dev/null; tjs sum\n"
                  "tjs use 2>/dev/null; tjs sum\n"
                  'printf "%s\\n" "$PATH"\n')
        r = subprocess.run(["/bin/bash", "-c", script], capture_output=True,
                           text=True, env=e, cwd=self.d,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.stdout.splitlines(), [
            "copy v0.2.0: sum", "copy v0.3.0: sum", e["PATH"]], r.stderr)

    def test_a_default_that_is_gone_runs_nothing(self):
        import shutil
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        shutil.rmtree(b)                    # deleted by hand
        for argv in (("sum",), ("versions",), ()):
            with self.subTest(argv=argv):
                r = self.launch(*argv)
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("the default taxjson, v0.3.0, is not installed "
                              "any more", r.stderr)
                # ... and names who can mend it, by its path.
                self.assertIn(f"{self.tjs} versions", r.stderr)
                self.assertIn(f"{self.tjs} default vX.Y.Z", r.stderr)
                self.assertIn("Nothing was run.", r.stderr)
        st = self.listed()
        self.assertEqual(st["default"]["state"], "missing")
        self.assertEqual(st["default"]["version"], "v0.3.0")
        self.assertIsNone(st["default"]["path"])
        self.assertIn("the default is v0.3.0, which is not installed",
                      " ".join(st["problems"]))
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  default: +v0\.3\.0, not installed$")
        r = self.default()
        self.assertEqual(r.returncode, 1)
        self.assertIn("which is not installed", r.stderr)
        # Nothing is picked in its place; naming another mends it.
        self.assertEqual(self.pointer.read_text(), "v0.3.0\n")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        # No default file, one that names no version, a link: nothing runs.
        for plant in (lambda: self.pointer.unlink(),
                      lambda: self.pointer.write_text("../v0.2.0\n"),
                      lambda: self.pointer.write_text("\n"),
                      lambda: (self.pointer.unlink(), self.pointer.symlink_to(
                          self.d / "elsewhere"))):
            plant()
            r = self.launch("sum")
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("no default taxjson is set", r.stderr)
        self.assertEqual(vs.default_tag(self.env()), None)
        # The manager gone too: the installer line.
        (self.versions / vs.MANAGER_PTR).unlink()
        r = self.launch("sum")
        self.assertIn("https://taxjson.com/install.sh", r.stderr)
        # A default written again replaces the link (never through it).
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.assertFalse(self.pointer.is_symlink())
        self.assertFalse((self.d / "elsewhere").exists())

    def test_a_reader_sees_the_old_default_or_the_new_one(self):
        self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        e = self.env()
        going = self.d / "going"
        going.write_text("")
        # A shell that runs the launcher for as long as the file is there.
        reader = subprocess.Popen(
            ["/bin/bash", "-c",
             f'while [ -e "{going}" ]; do "{self.launchers}/tjs" --version '
             '|| echo "FAILED $?"; done'],
            env=e, cwd=self.d, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for tag in ("v0.3.0", "v0.2.0") * 4:
                r = self.installer("--default", tag)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            going.unlink()
            out, _ = reader.communicate(timeout=120)
        said = set(out.splitlines())
        self.assertTrue(said, "the reader ran")
        self.assertLessEqual(said, {"taxjson 0.2.0", "taxjson 0.3.0"})
        # A reader that opened the file twice
        # (a check, then the read) saw "no default" when the rename fell
        # between. The file renamed over as fast as a shell can, as the
        # installer does it, for as long as the launcher runs 300 times:
        # every run is one of the two releases (two opens failed about
        # one run in three here).
        flip = self.d / "flip"
        flip.write_text("")
        d = self.pointer
        flipper = subprocess.Popen(
            ["/bin/bash", "-c",
             f'while [ -e "{flip}" ]; do for v in v0.2.0 v0.3.0; do '
             f'printf "%s\\n" "$v" > "{d}.new.x"; mv -f "{d}.new.x" "{d}"; '
             'done; done'],
            env=e, cwd=self.d, stdin=subprocess.DEVNULL)
        try:
            r = subprocess.run(
                ["/bin/bash", "-c",
                 f'for i in $(seq 1 300); do "{self.launchers}/tjs" '
                 '--version || echo "FAILED $?"; done'],
                env=e, cwd=self.d, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=600)
        finally:
            flip.unlink()
            flipper.wait(timeout=60)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 300, r.stderr[-500:])
        self.assertLessEqual(set(lines), {"taxjson 0.2.0", "taxjson 0.3.0"},
                             r.stderr[-500:])
        self.assertEqual(r.stderr, "")
        # The manager's file the same way, read by a copy's shim: two
        # programs that say who they are.
        d = self.versions / vs.MANAGER_PTR
        for n in ("1", "2"):
            exe = self.d / f"m{n}" / "tjs"
            exe.parent.mkdir()
            exe.write_text(f"#!/bin/sh\necho manager {n}\n")
            exe.chmod(0o755)
        flip.write_text("")
        flipper = subprocess.Popen(
            ["/bin/bash", "-c",
             f'while [ -e "{flip}" ]; do for n in 1 2; do '
             f'printf "%s\\n" "{self.d}/m$n/tjs" > "{d}.new.x"; '
             f'mv -f "{d}.new.x" "{d}"; done; done'],
            env=e, cwd=self.d, stdin=subprocess.DEVNULL)
        try:
            # (not before the first flip: until then the file names the
            # real manager, whose answer is neither of the two)
            end = time.monotonic() + 60
            while not d.read_text().startswith(f"{self.d}/m"):
                self.assertLess(time.monotonic(), end, "no flip yet")
                time.sleep(0.01)
            r = subprocess.run(
                ["/bin/bash", "-c",
                 f'for i in $(seq 1 300); do "{self.launchers}/tjs" '
                 'versions || echo "FAILED $?"; done'],
                env=e, cwd=self.d, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=600)
        finally:
            flip.unlink()
            flipper.wait(timeout=60)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 300, r.stderr[-500:])
        self.assertLessEqual(set(lines), {"manager 1", "manager 2"},
                             r.stderr[-500:])
        # One open a read, in all three readers (the text, held).
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertEqual(text.count("tr '\\000' '\\001' < "), 3)
        self.assertNotIn("cmp -s - ", text)

    def test_uninstall_refuses_the_default(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("v0.3.0 is the default: not removed", r.stderr)
        self.assertIn("tjs default vX.Y.Z", r.stderr)
        self.assertTrue(b.is_dir())
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(b.exists())
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        # A default that came to name the copy while it was being removed
        # (two commands at once): the copy is put back.
        self.install("v0.3.0")
        real = os.rename

        def racing(src, dst):
            real(src, dst)
            self.pointer.write_text("v0.3.0\n")
        with mock.patch.dict(os.environ, self.env()), \
                mock.patch.object(os, "rename", racing), \
                self.assertRaises(vs.VersionsError) as cm:
            vs.remove("v0.3.0", b)
        self.assertIn("became the default meanwhile", cm.exception.text)
        self.assertTrue((b / ch.PINNED_MARKER).is_file())
        self.assertEqual([p.name for p in self.versions.iterdir()
                          if p.name.startswith(".removing")], [])


class TestStateLock(_Installed):
    def lock(self, pid, start=None):
        d = self.versions / ".state.lock"
        d.mkdir(parents=True)
        said = (vs._proc_id(pid) if start is None
                else f"{pid} {' '.join(start.split())}")
        (d / "pid").write_text(f"{said}\n")
        return d

    def test_a_live_holder_is_waited_for_then_nothing_is_done(self):
        self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        lock = self.lock(os.getpid())           # a holder that lives
        for run in (lambda: self.default("v0.3.0", TAXJSON_STATE_WAIT="2"),
                    lambda: self.installer("--default", "v0.3.0",
                                           TAXJSON_STATE_WAIT="2"),
                    # (the mirror's fetch waits on it too)
                    lambda: self.installer("--add", "v0.1.0",
                                           TAXJSON_STATE_WAIT="2")):
            r = run()
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("is running", r.stderr)
            self.assertIn(f"process {os.getpid()}", r.stderr)
            self.assertIn(str(lock), r.stderr)
            self.assertIn("nothing was done", r.stderr)
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertFalse((self.versions / "v0.1.0").exists())
        self.assertFalse((self.versions / ".v0.1.0.lock").exists())
        self.assertEqual((lock / "pid").read_text().split()[0],
                         str(os.getpid()), "another run's lock is left")

    def test_a_dead_holders_lock_is_taken_over(self):
        self.install("v0.2.0", "v0.3.0")
        p = subprocess.Popen(["/bin/true"])
        p.wait()
        lock = self.lock(p.pid, "Mon Jan  1 00:00:00 2001")
        r = self.default("v0.3.0", TAXJSON_STATE_WAIT="2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.pointer.read_text(), "v0.3.0\n")
        self.assertFalse(lock.exists())

    def test_a_layout_a_newer_taxjson_made_is_not_touched(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        layout = self.versions / vs.LAYOUT_FILE
        self.assertEqual(layout.read_text(), f"{vs.MANAGER_API}\n")
        for said in (str(vs.MANAGER_API + 1), "x"):
            layout.write_text(said + "\n")
            for argv in (("versions",), ("default",), ("default", "v0.3.0"),
                         ("install", "v0.1.0"), ("install", "stable")):
                with self.subTest(said=said, argv=argv):
                    r = self.run_tjs(*argv)
                    self.assertEqual((r.returncode, r.stdout), (2, ""),
                                     r.stderr)
                    self.assertIn("a layout this taxjson does not know",
                                  r.stderr)
            for args in (("--default", "v0.3.0"), ("--add", "v0.1.0")):
                r = self.installer(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("a layout this installer does not know",
                              r.stderr)
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertFalse((self.versions / "v0.1.0").exists())


# ------------------------------------------------------------ the manager
class TestManager(_Installed):
    def release_with_the_commands(self, tag):
        """A release whose source says MANAGER_API: the installer may
        make its copy the manager."""
        lib = self.dev / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True, exist_ok=True)
        (lib / "versions.py").write_text(
            f"# {tag}\nMANAGER_API = {vs.MANAGER_API}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
        self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")

    def manager_file(self):
        return (self.versions / vs.MANAGER_PTR).read_text()

    def test_the_newest_copy_that_has_the_commands_is_the_manager(self):
        self.release_with_the_commands("v0.6.0")
        self.release_with_the_commands("v0.7.0")
        # A release without them: the tjs that ran the install (a path).
        self.install("v0.2.0")
        self.assertEqual(self.manager_file(), f"{self.tjs}\n")
        r = self.run_tjs("install", "v0.6.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.6.0 now runs the version commands", r.stdout)
        self.assertEqual(self.manager_file(), "v0.6.0\n")
        st = self.listed()
        self.assertEqual(st["manager"], {
            "version": "v0.6.0",
            "path": f"{self.versions}/v0.6.0/venv/bin/tjs",
            "dir": f"{self.versions}/v0.6.0", "state": "ok",
            "problem": None})
        self.assertEqual([(v["version"], v["is_manager"])
                          for v in st["versions"]],
                         [("v0.6.0", True), ("v0.2.0", False)])
        self.assertEqual(st["problems"], [])
        # (no default: the manager's row says so)
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.6\.0  manager$")
        # A newer one takes the role; an older one, or a release without
        # the commands, never takes it back.
        self.install("v0.7.0")
        self.assertEqual(self.manager_file(), "v0.7.0\n")
        r = self.run_tjs("uninstall", "v0.6.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("install", "v0.6.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("now runs the version commands", r.stdout)
        self.install("v0.3.0")
        self.assertEqual(self.manager_file(), "v0.7.0\n")
        # The manager that is the default too is not marked apart.
        self.assertEqual(self.default("v0.7.0").returncode, 0)
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.7\.0  default  ←latest$")
        # A manager file that names a copy without the commands (edited)
        # is replaced by the next copy that has them, whatever its number.
        (self.versions / vs.MANAGER_PTR).write_text("v0.3.0\n")
        r = self.run_tjs("uninstall", "v0.6.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.install("v0.6.0")
        self.assertEqual(self.manager_file(), "v0.7.0\n")

    def test_an_old_release_as_the_default_answers_every_version_command(self):
        # The default: a release from before these commands (a stub that
        # knows nothing). The manager: a program that says what it was
        # handed.
        mgr = self.d / "manager" / "tjs"
        mgr.parent.mkdir()
        mgr.write_text(_MANAGER)
        mgr.chmod(0o755)
        old = self.fake_copy("v0.2.0", manager=mgr)
        r = self.installer("--default", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for argv in (("install", "v0.3.0"), ("versions", "--json"),
                     ("use", "--emit"), ("default",), ("default", "v0.9.0"),
                     ("upgrade",), ("uninstall", "v0.9.0", "--yes"),
                     ("channels", "all")):
            for name in ("tjs", "taxjson"):
                with self.subTest(argv=argv, name=name):
                    r = self.launch(*argv, name=name)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout.splitlines()[:2], [
                        f"manager: {' '.join(argv)}",
                        "from=v0.2.0 override=unset"])
        # Everything else is the old release's own.
        r = self.launch("sum", "--json")
        self.assertEqual(r.stdout.splitlines()[0], "copy v0.2.0: sum --json")
        # In a shell switched to the old release, the same.
        e = self.env()
        e["PATH"] = f"{old}/bin:{self.launchers}:{e['PATH']}"
        r = subprocess.run(["tjs", "versions"], capture_output=True,
                           text=True, env=e, cwd=self.d)
        self.assertEqual(r.stdout.splitlines()[0], "manager: versions")
        # The manager removed by hand: the version commands stop and say
        # so; nothing else is run for them; the release still runs.
        mgr.unlink()
        for argv in (("versions",), ("default", "v0.2.0"), ("use",)):
            r = self.launch(*argv)
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("is run by the manager tjs, and it is gone",
                          r.stderr)
            self.assertIn("Nothing was run.", r.stderr)
        self.assertEqual(self.launch("sum").stdout.splitlines()[0],
                         "copy v0.2.0: sum")
        # A tjs that has the commands, by its path, says what is wrong
        # and records itself by its next install.
        st = self.listed()
        self.assertEqual(st["manager"]["state"], "missing")
        self.assertIn(f"the manager, {mgr}, is gone", " ".join(st["problems"]))
        self.install("v0.3.0")
        self.assertEqual(self.manager_file(), f"{self.tjs}\n")
        r = self.launch("versions", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["manager"]["state"], "ok")

    def test_uninstall_moves_the_managers_role_first_or_refuses(self):
        only = self.fake_copy("v0.9.0", manager="v0.9.0", capable=True)
        self.fake_copy("v0.2.0", manager=False)
        r = self.run_tjs("uninstall", "v0.9.0", "--yes")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("v0.9.0 runs the version commands", r.stderr)
        self.assertIn("tjs install latest", r.stderr)
        self.assertTrue(only.is_dir())
        self.assertEqual(self.manager_file(), "v0.9.0\n")
        # Another installed release has them: the role moves, said, and
        # the copy goes. (A stub is no git checkout: `unknown` is not
        # taken for a release, so the heir is a real install.)
        lib = self.dev / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True)
        (lib / "versions.py").write_text(f"MANAGER_API = {vs.MANAGER_API}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "release v0.6.0")
        self.git(self.dev, "tag", "-a", "v0.6.0", "-m", "taxjson v0.6.0")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        self.assertEqual(vs.manager_successor("v0.9.0", self.env()), None)
        self.install("v0.6.0")
        self.assertEqual(vs.manager_successor("v0.9.0", self.env()), "v0.6.0")
        # (the installer itself gave the role to the copy it can check)
        (self.versions / vs.MANAGER_PTR).write_text("v0.9.0\n")
        r = self.run_tjs("uninstall", "v0.9.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.6.0 now runs the version commands", r.stdout)
        self.assertIn("v0.9.0 uninstalled", r.stdout)
        self.assertFalse(only.exists())
        self.assertEqual(self.manager_file(), "v0.6.0\n")
        self.assertEqual([p.name for p in self.versions.iterdir()
                          if ".new." in p.name], [])

    def test_the_manager_that_is_running_hands_its_own_removal_on(self):
        """`tjs uninstall vM` typed where vM is the manager: the command
        runs IN vM. The role moves, and the heir removes the copy: the
        folder of a running program is never deleted under it."""
        import argparse
        from taxjson.cli import versions as cli
        m = self.fake_copy("v0.9.0", manager="v0.9.0", capable=True)
        lib = self.dev / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True)
        (lib / "versions.py").write_text(f"MANAGER_API = {vs.MANAGER_API}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "release v0.6.0")
        self.git(self.dev, "tag", "-a", "v0.6.0", "-m", "taxjson v0.6.0")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        heir, = self.install("v0.6.0")
        (self.versions / vs.MANAGER_PTR).write_text("v0.9.0\n")

        class Handed(Exception):
            pass

        def execve(exe, argv, env):
            raise Handed(exe, argv, env.get(vs.SHIM_FROM_ENV))
        e = self.env(TAXJSON_SHIM_FROM="v0.2.0")
        with mock.patch.dict(os.environ, e, clear=True), \
                mock.patch.object(vs, "running_root", lambda: m), \
                mock.patch.object(os, "execve", execve), \
                mock.patch.object(cli._out, "put", lambda *a, **k: None), \
                self.assertRaises(Handed) as cm:
            cli.cmd_uninstall(argparse.Namespace(version="v0.9.0", yes=True))
        self.assertEqual(cm.exception.args, (
            f"{heir}/venv/bin/tjs",
            [f"{heir}/venv/bin/tjs", "uninstall", "v0.9.0", "--yes"], None))
        self.assertEqual(self.manager_file(), "v0.6.0\n")
        self.assertTrue(m.is_dir(), "not removed by the program in it")
        # With no heir it is refused as the running program was before.
        (self.versions / vs.MANAGER_PTR).write_text(f"{self.tjs}\n")
        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(vs, "running_root", lambda: m), \
                self.assertRaises(vs.VersionsError) as cm2:
            vs.uninstall_check("v0.9.0")
        self.assertIn("is the taxjson running this command",
                      cm2.exception.text)

    def test_shims_an_older_installer_wrote_are_written_again(self):
        # A copy as the installer of 2026-11-30 left it: shims without a
        # shim-api line that read the copy's own .taxjson-manager.
        old_shim = re.sub(r"# shim-api: \d+\n", "", SHIM).replace(
            'root=${here%/*}', 'root=${here%/*} # old')
        self.assertNotEqual(old_shim, SHIM)
        a = self.fake_copy("v0.2.0", manager=False)
        for exe in (a / "bin").iterdir():
            exe.write_text(old_shim)
        (a / ".taxjson-manager").write_text(f"{self.tjs}\n")
        mine = a / "bin" / "notes.txt"          # not a shim: left alone
        mine.write_text("x\n")
        self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0: its launcher scripts", r.stdout)
        for name in ("tjs", "taxjson", "taxjson-explain"):
            self.assertEqual((a / "bin" / name).read_text(), SHIM)
            self.assertTrue(os.access(a / "bin" / name, os.X_OK))
        self.assertEqual(mine.read_text(), "x\n")
        self.assertEqual(sorted(p.name for p in (a / "bin").iterdir()),
                         ["notes.txt", "taxjson", "taxjson-explain", "tjs"])
        self.assertFalse((a / ".taxjson-manager").exists())
        self.assertEqual(self.manager_file(), f"{self.tjs}\n")
        # Once: the next run says nothing of it.
        r = self.run_tjs("install", "v0.1.0")
        self.assertNotIn("its launcher scripts", r.stdout)
        # `--default` mends them too, and takes the copy's own manager
        # file when no manager is recorded.
        for exe in (a / "bin").iterdir():
            if exe.name != "notes.txt":
                exe.write_text(old_shim)
        (a / ".taxjson-manager").write_text(f"{self.tjs}\n")
        (self.versions / vs.MANAGER_PTR).unlink()
        r = self.installer("--default", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((a / "bin" / "tjs").read_text(), SHIM)
        self.assertEqual(self.manager_file(), f"{self.tjs}\n")
        # A manager file naming a shim is not taken (the tjs on PATH that
        # runs the installer is, when it is none).
        (self.versions / vs.MANAGER_PTR).unlink()
        (a / "bin" / "tjs").write_text(old_shim)
        (a / ".taxjson-manager").write_text(f"{a}/bin/tjs\n")
        r = self.installer("--default", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.manager_file(), f"{self.tjs}\n")
        self.assertFalse((a / ".taxjson-manager").exists())

    def test_the_shell_function_of_a_copy_names_no_copy(self):
        # Printed by a tjs outside the versions folder: that tjs.
        code = vs.init_code("bash", self.tjs)
        self.assertIn(f"{vs.FUNCTION_ENV}=1 {self.tjs} \"$" "@\"", code)
        # Printed by the manager copy (handed `use --init` by a shim): the
        # tjs on PATH, never the path of a copy that can be uninstalled.
        code = vs.init_code("bash", None)
        self.assertIn(f'{vs.FUNCTION_ENV}=1 command tjs "$' '@"', code)
        self.assertIn(f'{vs.FUNCTION_ENV}=1 command taxjson "$' '@"', code)
        self.assertNotIn(str(self.versions), code)
        m = self.fake_copy("v0.9.0", manager="v0.9.0", capable=True)
        with mock.patch.object(sys, "executable",
                               str(m / "venv" / "bin" / "python")), \
                self.assertRaises(vs.VersionsError):
            vs.manager_exe(dict(self.env(), PATH=f"{m}/bin:{SYSTEM_PATH}"),
                           argv0=str(m / "venv" / "bin" / "tjs"))

if __name__ == "__main__":
    unittest.main()
