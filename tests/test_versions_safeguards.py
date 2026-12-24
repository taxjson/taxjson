"""The version commands' safeguards: what the mirror of the repository,
the default's and the manager's files, the versions folder's lock, the
rule for a version command on a line, a broken copy and the installer's
own environment must refuse, leave as it was, or mend. Each test opens
with what once went wrong. The fixtures:
tests/_support/release_versions.py.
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


# --------------------------- the mirror, the manager's file, the pointers
class TestMirrorManagerAndPointers(_Installed):
    def test_a_withdrawn_release_is_not_installed_and_never_latest(self):
        """The mirror kept a tag the repository had deleted, so
        `tjs install latest` built the withdrawn release as latest."""
        a, b = self.install("v0.2.0", "v0.3.0")
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("latest → release v0.2.0", r.stdout)
        self.assertFalse(b.exists())
        # By hand too: the tag must be on the remote now.
        r = self.installer("--add", "v0.3.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("There is no release v0.3.0", r.stderr)
        self.assertFalse(b.exists())
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("there is no release v0.3.0", r.stderr)
        # beta still names it in channels.json: not a release any more.
        r = self.run_tjs("install", "beta")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not an annotated release tag", r.stderr)
        self.assertEqual([v["version"] for v in self.listed()["versions"]],
                         ["v0.2.0"])

    def test_an_installed_copy_of_a_withdrawn_release_stays_and_is_said(self):
        a, b = self.install("v0.2.0", "v0.3.0")
        st = self.listed()
        self.assertEqual([v["withdrawn"] for v in st["versions"]],
                         [False, False])
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        # Not read again yet: the marks are the last reading's, dated.
        st = self.listed()
        self.assertEqual(st["versions"][0]["channels"], ["beta", "latest"])
        self.assertRegex(st["channels"]["read_at"], r"^\d{4}-\d\d-\d\d$")
        r = self.run_tjs("install", "latest")          # reads the remote
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.listed()
        row = st["versions"][0]
        self.assertEqual((row["version"], row["state"], row["withdrawn"]),
                         ("v0.3.0", "installed", True))
        self.assertEqual(row["channels"], [])   # (no channel's mark)
        self.assertEqual(st["channels"]["latest"], "v0.2.0")
        self.assertEqual(st["versions"][1]["channels"], ["stable", "latest"])
        self.assertIn("v0.3.0: the repository no longer has this release",
                      " ".join(st["problems"]))
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.3\.0  withdrawn$")
        # A tag named like the mirror's own name for that release does
        # not hide the withdrawal (a ref is looked up by its exact name).
        self.git(self.dev, "tag", "refs/staging/tags/v0.3.0", "v0.2.0")
        self.git(self.dev, "push", "-q", "origin",
                 "refs/tags/refs/staging/tags/v0.3.0")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("refs/tags/refs/staging/tags/v0.3.0", self.git(
            self.versions / vs.MIRROR, "for-each-ref",
            "--format=%(refname)"))
        row = self.listed()["versions"][0]
        self.assertEqual((row["version"], row["withdrawn"]),
                         ("v0.3.0", True))
        # It stays installed and usable.
        r = self.run_tjs("use", "--emit", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        self.assertEqual(self.launch("sum").stdout, "copy v0.3.0: sum\n")
        # Without a reading (no mirror) nothing is said of it.
        import shutil
        shutil.rmtree(self.versions / vs.MIRROR)
        self.assertEqual([v["withdrawn"] for v in self.listed()["versions"]],
                         [None, None])

    def old_layout_link(self):
        """~/.local/bin/tjs as the old layout has it: a link to the
        installing tjs."""
        self.launchers.mkdir(parents=True)
        link = self.launchers / "tjs"
        link.symlink_to(self.tjs)
        return link

    def test_the_manager_recorded_is_the_real_program_never_the_link(self):
        """Installed through ~/.local/bin/tjs, the manager was that
        path; once a launcher was written there it was its own manager."""
        link = self.old_layout_link()
        e = self.env()
        e["PATH"] = f"{self.launchers}:{self.stub}:{SYSTEM_PATH}"
        for extra in ({}, {"TAXJSON_MANAGER": str(link)}):
            (self.versions / vs.MANAGER_PTR).unlink(missing_ok=True)
            r = subprocess.run(["bash", str(REPO / "install.sh"), "--add",
                                "v0.2.0"], capture_output=True, text=True,
                               env=dict(e, **extra), cwd=self.d,
                               stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                             f"{self.tjs}\n")
        # A program IN the launchers' folder is never recorded.
        link.unlink()
        own = self.launchers / "tjs"
        own.write_text(self.tjs.read_text())
        own.chmod(0o755)
        (self.versions / vs.MANAGER_PTR).unlink()
        r = subprocess.run(["bash", str(REPO / "install.sh"), "--add",
                            "v0.2.0"], capture_output=True, text=True,
                           env=e, cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no manager tjs recorded", r.stdout)
        self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        own.unlink()
        # The walk that broke it: the link moved aside, the default set by
        # the old tjs by its path: every version command still works
        # through the launcher.
        (self.versions / vs.MANAGER_PTR).write_text(f"{self.tjs}\n")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        for argv in (("versions", "--json"), ("default",),
                     ("default", "v0.2.0"), ("use", "--init", "bash")):
            r = self.launch(*argv)
            self.assertEqual(r.returncode, 0, r.stderr)
        # A manager file that names the launcher, or a link to it or to
        # a shim, is gone for every reader; the next run mends it.
        via = self.d / "via" / "tjs"
        via.parent.mkdir()
        for named in (self.launchers / "tjs", via):
            via.unlink(missing_ok=True)
            via.symlink_to(self.launchers / "tjs")
            (self.versions / vs.MANAGER_PTR).write_text(f"{named}\n")
            self.assertEqual(vs.manager(self.env())["state"], "missing")
            r = self.launch("versions")
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("it is gone", r.stderr)
            r = self.run_tjs("install", "v0.2.0")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                             f"{self.tjs}\n")
            self.assertEqual(self.launch("versions").returncode, 0)

    def test_the_refusal_on_an_old_layout_says_only_what_is_true(self):
        """No "move it aside and run this again", no
        TAXJSON_BIN that is not read, no command that does not exist."""
        self.install("v0.2.0")
        link = self.old_layout_link()
        for env in ({}, {"TAXJSON_BIN": str(self.d / "bin2")}):
            r = self.default("v0.2.0", **env)
            self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
            self.assertIn(f"{link} is not taxjson's launcher: it is a link "
                          f"to {self.tjs}", r.stderr)
            self.assertIn("never replaces another install's link or program",
                          r.stderr)
            self.assertIn("the default was not changed", r.stderr)
            self.assertIn("No default is set, as before.", r.stderr)
            for untrue in ("TAXJSON_BIN", "Move it aside", "move it aside",
                           "run this again", "is not the default"):
                self.assertNotIn(untrue, r.stderr)
            self.assertFalse((self.d / "bin2").exists())
        self.assertTrue(link.is_symlink())
        self.assertFalse(self.pointer.exists())
        # Refused where the release is the default already (the launcher
        # replaced by another program since): one statement, a true one.
        link.unlink()
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        (self.launchers / "tjs").unlink()
        (self.launchers / "tjs").symlink_to(self.tjs)
        r = self.default("v0.2.0")
        self.assertEqual(r.returncode, 2)
        self.assertIn("The default is v0.2.0, as before.", r.stderr)
        self.assertNotIn("is not the default", r.stderr)

    def ready_for_the_probe(self):
        """This test's tjs, its answer to install.sh's `has_commands` probe
        (`default --help`, from /, no TAXJSON_* but TAXJSON_OFFLINE=1 and
        COLUMNS=200) ready: the real program's answer, taken once here
        with no time limit, given at once; every other command line runs
        the real program as before. The probe gives up after 10 seconds,
        which a Python start can outlast on a loaded machine (backlog
        TJ-5704): what is tested here is what the installer does with the
        answer, not how fast this tree starts."""
        e = {k: v for k, v in self.env().items() if not k.startswith("TAXJSON_")}
        r = subprocess.run([str(self.tjs), "default", "--help"], cwd="/",
                           env=dict(e, TAXJSON_OFFLINE="1", COLUMNS="200"),
                           stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"^usage: (tjs|taxjson) default( |$)")
        answer = self.d / "tjs-default-help.txt"
        answer.write_text(r.stdout)
        real = self.tjs.read_text().split("\n", 1)[1]
        self.tjs.write_text(
            "#!/bin/sh\n"
            'if [ "$#" = 2 ] && [ "$1" = default ] && [ "$2" = --help ] '
            f'&& [ "$PWD" = / ]; then cat "{answer}"; exit 0; fi\n' + real)

    def test_every_run_looks_at_the_manager_and_mends_it(self):
        """Only a real build wrote the manager, so the messages
        naming `tjs install` were true for a new release only."""
        self.ready_for_the_probe()
        a, b = self.install("v0.2.0", "v0.3.0")
        pointer = self.versions / vs.MANAGER_PTR
        layout = self.versions / vs.LAYOUT_FILE
        gone = f"{self.d}/gone/tjs\n"
        for run in (lambda: self.run_tjs("install", "v0.2.0"),
                    lambda: self.installer("--add", "v0.2.0"),
                    lambda: self.default("v0.2.0"),
                    lambda: self.installer("--default", "v0.3.0")):
            for plant in (lambda: pointer.write_text(gone),
                          lambda: pointer.unlink(),
                          lambda: pointer.write_text("v0.9.9\n"),
                          lambda: pointer.write_text(f"{self.tjs}\r\n")):
                plant()
                layout.unlink(missing_ok=True)
                r = run()
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(pointer.read_text(), f"{self.tjs}\n")
                self.assertEqual(layout.read_text(), f"{vs.MANAGER_API}\n")
        pointer.write_text(gone)
        r = self.run_tjs("install", "v0.2.0")
        self.assertIn(f"the manager recorded ({self.d}/gone/tjs) is gone",
                      r.stdout)
        self.assertNotIn("manager", " ".join(self.listed()["problems"]))
        # What `tjs versions` says to do is what mends it.
        pointer.write_text(gone)
        said = " ".join(self.listed()["problems"])
        self.assertIn("`tjs install vX.Y.Z` (an installed release will do)",
                      said)
        # A path manager that works is kept: not replaced by whichever
        # tjs ran the last build (and gone with that one's folder).
        pointer.write_text(f"{self.tjs}\n")
        other = self.d / "throwaway" / "tjs"
        other.parent.mkdir()
        other.write_text(self.tjs.read_text())
        other.chmod(0o755)
        for run in (lambda: self.installer("--add", "v0.1.0",
                                           TAXJSON_MANAGER=str(other)),
                    lambda: self.installer("--add", "v0.1.0",
                                           TAXJSON_MANAGER=str(other)),
                    lambda: self.installer("--default", "v0.2.0",
                                           TAXJSON_MANAGER=str(other))):
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(pointer.read_text(), f"{self.tjs}\n")

    def test_a_manager_not_written_for_the_lock_is_by_the_next_run(self):
        """The state lock is held when a build ends.
        The copy is installed, said; the next run writes the manager."""
        hold = self.d / "pip.hold"
        hold.write_text("")
        first = subprocess.Popen(
            [str(self.tjs), "install", "v0.2.0"],
            env=self.env(STUB_PIP_HOLD=str(hold), TAXJSON_STATE_WAIT="2"),
            cwd=self.d, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        lock = self.versions / ".state.lock"
        try:
            # (pip runs after the mirror was read: its log gets a line)
            for _ in range(2400):
                if self.piplog.read_text().strip():
                    break
                time.sleep(0.05)
            self.assertTrue(self.piplog.read_text().strip())
            lock.mkdir()
            (lock / "pid").write_text(vs._proc_id(os.getpid()) + "\n")
        finally:
            hold.unlink()
            out, _ = first.communicate(timeout=300)
        self.assertEqual(first.returncode, 0, out)
        self.assertIn("the manager was not looked at", out)
        copy = self.versions / "v0.2.0"
        self.assertEqual(vs.copy_state(copy, "v0.2.0"), ("installed", ""))
        self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        self.assertFalse((self.versions / vs.LAYOUT_FILE).exists())
        (lock / "pid").unlink()
        lock.rmdir()
        self.assertIn("no manager is recorded",
                      " ".join(self.listed()["problems"]))
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already installed", r.stdout)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")
        self.assertEqual((self.versions / vs.LAYOUT_FILE).read_text(),
                         f"{vs.MANAGER_API}\n")
        self.assertEqual(self.listed()["problems"], [])

    def test_a_version_command_alone_does_not_read_taxjson_version(self):
        """Through the launcher (every shell now) and a copy's
        shim, the override was read before the command was looked at."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        e = self.env()
        for value in ("v0.3.0", "v0.9.9", "dev", "0.3.0", "nonsense"):
            for how in ("launcher", "shim"):
                with self.subTest(value=value, how=how):
                    env = dict(e, TAXJSON_VERSION=value)
                    exe = (self.launchers / "tjs" if how == "launcher"
                           else a / "bin" / "tjs")
                    env["PATH"] = f"{exe.parent}:{e['PATH']}"

                    def run(*argv):
                        return subprocess.run(
                            [str(exe), *argv], capture_output=True,
                            text=True, env=env, cwd=self.d,
                            stdin=subprocess.DEVNULL)
                    r = run("versions", "--json")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(json.loads(r.stdout)["override"], value)
                    r = run("default")
                    self.assertEqual((r.returncode, r.stdout),
                                     (0, f"default: v0.2.0  ({a})\n"),
                                     r.stderr)
                    r = run("install", "v0.3.0")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("already installed", r.stdout)
                    r = run("use", "--emit")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    # Anything else still obeys it (or stops).
                    r = run("sum")
                    if value in ("v0.3.0", "0.3.0"):
                        self.assertEqual(r.stdout, "copy v0.3.0: sum\n")
                    else:
                        self.assertEqual((r.returncode, r.stdout), (2, ""))
                    # ... and a version command chained with another is
                    # refused whole, as before.
                    r = run("versions", "sum")
                    self.assertEqual((r.returncode, r.stdout), (2, ""))
        # An install typed with the variable naming the release to build.
        r = self.launch("install", "v0.1.0", TAXJSON_VERSION="v0.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.versions / "v0.1.0" / ch.PINNED_MARKER).is_file())

    def test_the_manager_acts_on_the_launchers_own_versions_folder(self):
        """Built under TAXJSON_VERSIONS_DIR, then a shell without
        it: `tjs sum` ran the copy, `tjs versions` showed another folder."""
        vdir = self.d / "data vers"
        named = {"TAXJSON_VERSIONS_DIR": str(vdir)}
        for tag in ("v0.2.0", "v0.3.0"):
            r = self.run_tjs("install", tag, **named)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default("v0.2.0", **named).returncode, 0)
        a = vdir / "v0.2.0"
        for run in (lambda *argv, **env: self.launch(*argv, **env),
                    lambda *argv, **env: subprocess.run(
                        [str(a / "bin" / "tjs"), *argv], capture_output=True,
                        text=True, env=self.env(**env), cwd=self.d,
                        stdin=subprocess.DEVNULL)):
            r = run("versions", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            st = json.loads(r.stdout)
            self.assertEqual(st["versions_dir"], str(vdir))
            self.assertEqual(st["default"]["version"], "v0.2.0")
            self.assertEqual([v["version"] for v in st["versions"]],
                             ["v0.3.0", "v0.2.0"])
            r = run("default")
            self.assertEqual((r.returncode, r.stdout),
                             (0, f"default: v0.2.0  ({a})\n"), r.stderr)
            # The same folder named (another spelling of it too): fine.
            for same in (str(vdir), f"{vdir}/../{vdir.name}/"):
                r = run("default", TAXJSON_VERSIONS_DIR=same)
                self.assertEqual(r.returncode, 0, r.stderr)
            # Another folder named in the shell: refused, said: the
            # command is never run on one folder by another's tjs.
            for other in (str(self.versions), str(self.d / "nowhere"),
                          "relative"):
                r = run("versions", TAXJSON_VERSIONS_DIR=other)
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("names another versions folder than the one "
                              "this tjs is in", r.stderr)
                self.assertIn("Nothing was run.", r.stderr)
                r = run("default", "v0.3.0", TAXJSON_VERSIONS_DIR=other)
                self.assertEqual(r.returncode, 2)
            # ... and what is not a version command does not read it.
            r = run("sum", TAXJSON_VERSIONS_DIR=str(self.versions))
            self.assertEqual(r.stdout, "copy v0.2.0: sum\n")
        self.assertEqual(self.launch("default", "v0.3.0").returncode, 0)
        self.assertEqual((vdir / vs.DEFAULT_FILE).read_text(), "v0.3.0\n")
        self.assertFalse(self.versions.exists())

    def test_a_launcher_that_cannot_be_written_leaves_the_default(self):
        """The default's file was written first: exit 1 with the
        default moved, and two statements that disagreed."""
        if os.geteuid() == 0:
            self.skipTest("a folder's mode does not stop uid 0")
        self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        tjs = self.launchers / "tjs"
        tjs.write_text(tjs.read_text() + "# edited: to be written again\n")
        self.launchers.chmod(0o555)
        try:
            for args in (("v0.3.0",), ("v0.3.0", "--json")):
                r = self.default(*args)
                self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
                self.assertIn("the default was not changed", r.stderr)
                self.assertIn("The default is v0.2.0, as before.", r.stderr)
                self.assertNotIn("is not the default", r.stderr)
                self.assertNotIn("The default is v0.3.0", r.stderr)
                self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
            self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
            self.assertFalse((self.versions / ".state.lock").exists())
        finally:
            self.launchers.chmod(0o755)
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        # In install.sh the launchers' texts are written beside their
        # places before the default's file (what cannot be written stops
        # the move with nothing changed), and renamed into place after.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        body = text[text.index("\nswitch_default() {"):]
        body = body[:body.index("\n}\n")]
        beside = body.index('launcher_text > "$f.new.$$"')
        pointer = body.index('put_line "$VDIR/default" "$tag"')
        renamed = body.index('mv -f "$f.new.$$" "$f"')
        self.assertLess(beside, pointer)
        self.assertLess(pointer, renamed)

    def test_the_old_layout_reads_nothing_new_from_the_environment(self):
        """`newest`, `named`, `is_release` moved out of main() and
        read RSRC and RMAIN, which a caller's environment could set."""
        leaked = dict(RSRC=str(self.d / "nowhere"), RMAIN="refs/tags/v0.1.0",
                      DRY_TMP="/x", TARGET="v0.1.0", CUR="v9.9.9",
                      MIRROR="/x", VDIR="/x", LOCK="/x", SBS_ME="1 x",
                      STATE_HELD="/x", MIRROR_SYNCED="1", LOCK_HOW="x",
                      LOCK_PID="1", SBS_MADE="/x", SBS_LOCKED="1",
                      ADD_CHANNEL="beta", SETDEF="", GIT_FLOOR="99",
                      LAYOUT="0", SHIM_API="0")
        outs = []
        for extra in ({}, leaked):
            r = self.installer("--channel", "stable", TAXJSON_DRY_RUN="1",
                               TAXJSON_DIR=str(self.d / "inst"),
                               TAXJSON_BIN=str(self.d / "instbin"), **extra)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("channel stable → release v0.2.0", r.stdout)
            outs.append(re.sub(r"/tmp\S*", "TMP", r.stdout))
        self.assertEqual(outs[0], outs[1])
        self.assertFalse((self.d / "inst").exists())
        # ... and neither does --add.
        r = self.installer("--add", "stable", **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stable → release v0.2.0", r.stdout)
        self.assertTrue((self.versions / "v0.2.0" / ch.PINNED_MARKER).is_file())

    def test_one_reading_of_a_pointer_file_in_shell_and_python(self):
        """`v0.2.0` with a CR, or a form feed and more, was the
        default for `tjs versions` and no default for the launcher."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        manager = self.versions / vs.MANAGER_PTR
        for text in ("v0.2.0\r\n", "v0.2.0\x0cv0.3.0\n", " v0.2.0\n",
                     "v0.2.0 \n", "\tv0.2.0\n", "v0.2.0\nv0.3.0\n",
                     "v0.2.0", "v0.2.0\n\n", "\nv0.2.0\n", "v0.2.0\x00\n",
                     "\n", "", "v0.2.0\n "):
            with self.subTest(text=text):
                if isinstance(text, bytes):
                    self.pointer.write_bytes(text)
                else:
                    self.pointer.write_bytes(text.encode())
                # Python: not set, and said as damaged.
                self.assertIsNone(vs.default_tag(self.env()))
                st = self.listed()
                self.assertEqual(st["default"]["state"], "unset")
                self.assertIn("is damaged", " ".join(st["problems"]))
                # The launcher: nothing runs.
                r = self.launch("sum")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("no default taxjson is set", r.stderr)
                # The installer: there was no default before this one.
                r = self.installer("--default", "v0.2.0")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout.splitlines()[0], "default: v0.2.0")
                self.assertEqual(self.pointer.read_bytes(), b"v0.2.0\n")
                # The manager's file by the same rule: gone for the shim,
                # not recorded for Python (and uninstall takes no version
                # from it).
                raw = (text if isinstance(text, bytes) else
                       text.replace("v0.2.0", str(self.tjs)).encode())
                manager.write_bytes(raw)
                self.assertEqual(vs.manager(self.env())["state"], "unset")
                r = self.launch("versions")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("it is gone", r.stderr)
                manager.write_text(f"{self.tjs}\n")
        # Exactly one line and its newline: the one spelling all read.
        self.assertEqual(vs.default_tag(self.env()), "v0.2.0")
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        self.assertEqual(self.launch("versions", "--json").returncode, 0)

    def test_a_held_state_lock_is_exit_2_on_every_path(self):
        """`tjs install vX.Y.Z` said exit 1; `tjs uninstall`
        took no lock at all."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        lock = self.versions / ".state.lock"
        lock.mkdir()
        (lock / "pid").write_text(vs._proc_id(os.getpid()) + "\n")
        wait = {"TAXJSON_STATE_WAIT": "2"}
        for argv in (("install", "v0.1.0"), ("install", "latest"),
                     ("default", "v0.3.0"), ("uninstall", "v0.3.0", "--yes")):
            with self.subTest(argv=argv):
                r = self.run_tjs(*argv, **wait)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("is running", r.stderr)
                self.assertIn(str(lock), r.stderr)
        self.assertTrue(b.is_dir())
        self.assertFalse((self.versions / "v0.1.0").exists())
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertEqual((lock / "pid").read_text().split()[0],
                         str(os.getpid()))
        # Uninstall takes a dead holder's lock over, and leaves none.
        p = subprocess.Popen(["/bin/true"])
        p.wait()
        (lock / "pid").write_text(f"{p.pid} Mon Jan 1 00:00:00 2001\n")
        r = self.run_tjs("uninstall", "v0.3.0", "--yes", **wait)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(b.exists())
        self.assertFalse(lock.exists())
        # While it holds the lock, a default cannot come to name the copy.
        with mock.patch.dict(os.environ, self.env(**wait), clear=True):
            with vs.state_locked():
                r = self.installer("--default", "v0.2.0", **wait)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                with self.assertRaises(vs.VersionsError) as cm:
                    with vs.state_locked():
                        pass
                self.assertEqual(cm.exception.code, 2)
        self.assertFalse(lock.exists())

    def test_a_git_older_than_the_floor_is_refused(self):
        """Before git 2.20 a fetch moved a tag silently."""
        old = self.d / "oldgit"
        old.mkdir()
        (old / "git").write_text(
            "#!/bin/sh\n"
            '[ "$1" = --version ] && { echo "git version 2.19.2"; exit 0; }\n'
            'exec /usr/bin/git "$' '@"\n')
        (old / "git").chmod(0o755)
        e = self.env()
        e["PATH"] = f"{old}:{e['PATH']}"
        r = subprocess.run(["bash", str(REPO / "install.sh"), "--add",
                            "v0.2.0"], capture_output=True, text=True, env=e,
                           cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("git 2.20 or newer is required (this is git 2.19.2)",
                      r.stderr)
        self.assertFalse((self.versions / vs.MIRROR).exists())
        self.assertFalse((self.versions / "v0.2.0").exists())
        (old / "git").write_text((old / "git").read_text().replace(
            "2.19.2", "2.20.0"))
        r = subprocess.run(["bash", str(REPO / "install.sh"), "--add",
                            "v0.2.0"], capture_output=True, text=True, env=e,
                           cwd=self.d, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_what_a_killed_mirror_clone_left_is_swept(self):
        """`.repo.new.<pid>` (the whole download) stayed for ever."""
        self.versions.mkdir(parents=True)
        left = self.versions / ".repo.new.99999"
        (left / "objects").mkdir(parents=True)
        (left / "objects" / "pack").write_text("x" * 100)
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"removed what an install that was stopped left: "
                      f"{left}", r.stdout)
        self.assertFalse(left.exists())
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()
                                if p.name.startswith(".repo")),
                         [vs.MIRROR, vs.REPOSITORY_FILE])
        # ... and with the mirror there (a later run) too.
        (left / "objects").mkdir(parents=True)
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(left.exists())

    def test_the_mirror_is_read_under_safe_bare_repository_explicit(self):
        """`git -C <mirror>` is refused there; the installer died
        with no word of why, `tjs versions` showed no channels."""
        cfg = self.d / "gitconfig"
        cfg.write_text("[safe]\n\tbareRepository = explicit\n")
        strict = {"GIT_CONFIG_GLOBAL": str(cfg)}
        for name, tag in (("v0.2.0", "v0.2.0"), ("stable", "v0.2.0"),
                          ("latest", "v0.3.0")):
            r = self.run_tjs("install", name, **strict)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(vs.copy_state(self.versions / tag, tag),
                             ("installed", ""))
        st = self.listed(**strict)
        self.assertEqual((st["channels"]["stable"], st["channels"]["beta"],
                          st["channels"]["latest"]),
                         ("v0.2.0", "v0.3.0", "v0.3.0"))
        self.assertEqual(st["channels"]["source"], str(self.origin))
        self.assertEqual([v["withdrawn"] for v in st["versions"]],
                         [False, False])
        self.assertEqual(st["problems"], [])
        e = self.env(**strict)
        del e["TAXJSON_REPO"]
        self.assertEqual(vs._repo_of(self.d / "nowhere", e), str(self.origin))

    def test_the_launcher_under_another_name_says_what_is_true(self):
        """`t -> ~/.local/bin/tjs`; `t sum` said the default is
        not installed any more."""
        self.install("v0.2.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        link = self.d / "t"
        link.symlink_to(self.launchers / "tjs")
        r = subprocess.run([str(link), "sum"], capture_output=True, text=True,
                           env=self.env(), cwd=self.d)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("the default taxjson, v0.2.0, has no program named t",
                      r.stderr)
        self.assertIn("run it by one of those names", r.stderr)
        self.assertNotIn("not installed any more", r.stderr)
        # A link named tjs or taxjson runs the default.
        for name in ("tjs", "taxjson"):
            other = self.d / "links" / name
            other.parent.mkdir(exist_ok=True)
            other.symlink_to(self.launchers / "tjs")
            r = subprocess.run([str(other), "sum"], capture_output=True,
                               text=True, env=self.env(), cwd=self.d)
            self.assertEqual(r.stdout, "copy v0.2.0: sum\n")


# ----------------------- moved tags, other folders, the lock, old shims
class TestMovedTagsLocksAndManagerRules(_Installed):
    def stub_manager(self):
        mgr = self.d / "manager" / "tjs"
        mgr.parent.mkdir()
        mgr.write_text(_MANAGER)
        mgr.chmod(0o755)
        return mgr

    def release_with_the_commands(self, tag):
        lib = self.dev / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True, exist_ok=True)
        (lib / "versions.py").write_text(
            f"# {tag}\nMANAGER_API = {vs.MANAGER_API}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
        self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")

    def test_a_tag_withdrawn_and_made_again_elsewhere_is_a_moved_tag(self):
        """The fetch pruned a deleted tag, so the tag made
        again on another commit came in as new: "already installed",
        `←latest`, on the copy of the old commit."""
        a, b = self.install("v0.2.0", "v0.3.0")
        mirror = self.versions / vs.MIRROR
        was = self.git(mirror, "--git-dir", str(mirror), "rev-parse",
                       "refs/tags/v0.3.0^{commit}")
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        r = self.run_tjs("install", "latest")           # a run in between
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("latest → release v0.2.0", r.stdout)
        # The mirror never forgets a tag it has seen; what the remote has
        # now is written apart, with the day.
        self.assertEqual(self.git(mirror, "--git-dir", str(mirror),
                                  "rev-parse", "refs/tags/v0.3.0^{commit}"),
                         was)
        lines = (mirror / vs.REMOTE_TAGS).read_text().splitlines()
        self.assertRegex(lines[0], r"^read \d{4}-\d\d-\d\d$")
        self.assertEqual(sorted(lines[1:]), ["v0.1.0", "v0.2.0"])
        row = self.listed()["versions"][0]
        self.assertEqual((row["withdrawn"], row["reissued"], row["remote"]),
                         (True, False, "withdrawn"))
        # Tagged again, on another commit.
        (self.dev / "f.txt").write_text("another\n")
        self.git(self.dev, "commit", "-q", "-am", "another commit")
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "again")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.3.0")
        for name in ("latest", "v0.1.0", "stable"):
            r = self.run_tjs("install", name)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("a release is never moved", r.stderr)
            self.assertIn("v0.3.0", r.stderr)
            self.assertNotIn("already installed", r.stdout)
        self.assertFalse((self.versions / "v0.1.0").exists())
        st = self.listed()
        row = st["versions"][0]
        # One answer a copy: tagged again elsewhere (no longer "withdrawn"
        # beside it), one `! ` line, no channel's mark.
        self.assertEqual((row["version"], row["remote"], row["reissued"],
                          row["withdrawn"], row["channels"]),
                         ("v0.3.0", "reissued", True, False, []))
        self.assertEqual(sum(p.startswith("v0.3.0:") for p in st["problems"]),
                         1, st["problems"])
        self.assertNotEqual(st["channels"]["latest"], "v0.3.0")
        self.assertIn("v0.3.0: the repository's v0.3.0 is another commit "
                      "than this copy's", " ".join(st["problems"]))
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.3\.0  tagged again elsewhere$")
        # The copy is the release as it was installed: still usable.
        self.assertEqual(self.default("v0.3.0").returncode, 0)

    def test_without_the_mirror_the_copies_own_tags_stand_in(self):
        """`.repo` removed by hand loses what the mirror had
        seen; an installed copy's own tag is then what a remote tag of
        that name is checked against."""
        import shutil
        a, b = self.install("v0.2.0", "v0.3.0")
        shutil.rmtree(self.versions / vs.MIRROR)
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        (self.dev / "f.txt").write_text("another\n")
        self.git(self.dev, "commit", "-q", "-am", "another commit")
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "again")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.3.0")
        for name in ("latest", "v0.1.0"):
            r = self.run_tjs("install", name)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("a release is never moved", r.stderr)
            self.assertIn(": v0.3.0.", r.stderr)
        self.assertFalse((self.versions / "v0.1.0").exists())
        st = self.listed()
        self.assertEqual([(v["version"], v["reissued"])
                          for v in st["versions"]],
                         [("v0.3.0", True), ("v0.2.0", False)])
        self.assertIn("v0.3.0: the repository's v0.3.0 is another commit",
                      " ".join(st["problems"]))
        # (nothing was read for good: no channels are shown from it)
        self.assertEqual(st["channels"]["latest"], None)
        # That copy uninstalled, the repository is read: its v0.3.0 is
        # the release now.
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("latest → release v0.3.0", r.stdout)
        self.assertEqual(self.listed()["problems"], [])

    def test_a_refused_reading_changes_nothing_and_is_not_forgotten(self):
        """Refused for a moved tag, the fetch had moved the
        mirror's main already: `tjs versions` showed the new channels."""
        self.install("v0.2.0")
        before = self.listed()["channels"]
        self.assertEqual(before["stable"], "v0.2.0")
        mirror = self.versions / vs.MIRROR
        main = self.git(mirror, "--git-dir", str(mirror), "rev-parse",
                        "refs/heads/main")
        orig = self.git(self.dev, "rev-parse", "v0.3.0^{commit}")
        # stable moves to v0.3.0 and v0.3.0 itself moves.
        (self.dev / "channels.json").write_text(
            '{"stable": "v0.3.0", "beta": "v0.3.0"}\n')
        self.git(self.dev, "commit", "-q", "-am", "Promote v0.3.0")
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "moved")
        self.git(self.dev, "push", "-q", "-f", "origin", "main", "v0.3.0")
        for _ in range(2):              # the next run stops again
            r = self.run_tjs("install", "latest")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("a release is never moved", r.stderr)
            self.assertIn("nothing was changed", r.stderr)
            self.assertEqual(self.listed()["channels"], before)
            self.assertEqual(self.git(mirror, "--git-dir", str(mirror),
                                      "rev-parse", "refs/heads/main"), main)
        # The repository's tag back where it was: read, and taken.
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "back", orig)
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        r = self.run_tjs("install", "stable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stable → release v0.3.0", r.stdout)
        self.assertEqual(self.listed()["channels"]["stable"], "v0.3.0")

    def test_default_leaves_another_versions_folders_launchers(self):
        """`tjs default` for folder B rewrote folder A's
        launchers without a word; A's page showed a default that did not
        run."""
        self.install("v0.2.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        b = self.d / "B"
        named = {"TAXJSON_VERSIONS_DIR": str(b)}
        r = self.run_tjs("install", "v0.3.0", **named)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = (self.launchers / "tjs").read_text()
        for run in (lambda: self.default("v0.3.0", **named),
                    lambda: self.installer("--default", "v0.3.0", **named)):
            r = run()
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(f"{self.launchers}/tjs is the launcher of another "
                          f"versions folder ({self.versions}), not of this "
                          f"one ({b})", r.stderr)
            self.assertIn(f"remove {self.launchers}/tjs and "
                          f"{self.launchers}/taxjson by hand", r.stderr)
            self.assertIn("the default was not changed", r.stderr)
        self.assertEqual((self.launchers / "tjs").read_text(), text)
        self.assertFalse((b / vs.DEFAULT_FILE).exists())
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        # The same folder through a link is this folder.
        link = self.d / "link-to-versions"
        link.symlink_to(self.versions)
        r = self.default("v0.2.0", TAXJSON_VERSIONS_DIR=str(link))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # What the refusal says to do works: B has the launchers now ...
        (self.launchers / "tjs").unlink()
        (self.launchers / "taxjson").unlink()
        self.assertEqual(self.default("v0.3.0", **named).returncode, 0)
        self.assertEqual(self.launch("sum").stdout, "copy v0.3.0: sum\n")
        # ... and A's page says whose launcher `tjs` on PATH is.
        path = f"{self.launchers}:{self.env()['PATH']}"
        st = self.listed(PATH=path)
        self.assertEqual(st["versions_dir"], str(self.versions))
        self.assertEqual(st["shell"]["launcher_versions_dir"], str(b))
        self.assertEqual((st["shell"]["kind"], st["shell"]["name"],
                          st["in_use"]), ("launcher", None, None))
        self.assertFalse(st["default"]["in_use"])
        said = " ".join(st["problems"])
        self.assertIn(f"is the launcher of another versions folder, {b}",
                      said)
        self.assertIn("this shell runs that folder's default", said)
        self.assertIn("`tjs` runs that folder's default, not this one's",
                      said)
        self.assertNotRegex(self.run_tjs("versions", PATH=path).stdout,
                            r"(?m)^  v0\.2\.0 .*←in use")

    def test_who_can_be_the_manager_is_one_rule_in_shell_and_python(self):
        """The installer made a modified copy the manager;
        Python's choice of an heir never would."""
        for tag in ("v0.6.0", "v0.7.0", "v0.8.0"):
            self.release_with_the_commands(tag)
        c6, c7, c8 = self.install("v0.6.0", "v0.7.0", "v0.8.0")
        plain, = self.install("v0.3.0")           # no version commands
        stub = self.fake_copy("v0.9.0", manager=False, capable=True)
        pointer = self.versions / vs.MANAGER_PTR

        def python_says():
            return [r["version"] for r in vs.copies(self.env())
                    if vs.can_manage(r)]

        def installer_says():
            # (no manager recorded, no path offered: a copy or nothing)
            pointer.unlink(missing_ok=True)
            r = self.installer("--add", "v0.3.0", TAXJSON_MANAGER="/nowhere",
                               PATH=f"{self.stub}:{SYSTEM_PATH}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return pointer.read_text().strip() if pointer.exists() else None

        steps = (
            (lambda: None, ["v0.8.0", "v0.7.0", "v0.6.0"]),
            # a tracked file edited: not the release as published
            (lambda: (c8 / "f.txt").write_text("edited\n"),
             ["v0.7.0", "v0.6.0"]),
            # moved off its tag (to another release's commit)
            (lambda: self.git(c7, "checkout", "-q", "refs/tags/v0.6.0"),
             ["v0.6.0"]),
            # its program gone
            (lambda: (c6 / "venv" / "bin" / "tjs").unlink(), []),
        )
        for change, want in steps:
            change()
            with self.subTest(want=want):
                # (the stub is no git checkout: `unknown` is never taken
                # for the release; v0.3.0 has no commands)
                self.assertEqual(python_says(), want)
                self.assertEqual(installer_says(), want[0] if want else None)
                for tag in want[:1]:
                    self.assertEqual(vs.manager_successor("v0.3.0",
                                                          self.env()), tag)
        self.assertTrue(stub.is_dir() and plain.is_dir())
        # As it happened: a modified copy is not given the role by
        # the next install.
        self.git(c7, "checkout", "-q", "refs/tags/v0.7.0")
        (c7 / "f.txt").write_text("edited\n")
        self.git(c8, "checkout", "-q", "--", "f.txt")
        r = self.run_tjs("uninstall", "v0.8.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("install", "v0.3.0")
        self.assertNotIn("v0.7.0 now runs", r.stdout)
        self.assertNotEqual(pointer.read_text(), "v0.7.0\n")

    def test_default_checks_the_copy_again_once_it_has_the_lock(self):
        """A `tjs default vX` that waited for the lock wrote a
        default naming a copy removed meanwhile, exit 0."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        lock = self.versions / ".state.lock"
        lock.mkdir()
        (lock / "pid").write_text(vs._proc_id(os.getpid()) + "\n")
        run = subprocess.Popen(
            ["bash", str(REPO / "install.sh"), "--default", "v0.3.0"],
            env=self.env(), cwd=self.d, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            line = run.stdout.readline()        # it says that it waits
            self.assertIn("waiting for another install", line)
            b.rename(self.versions / ".removing-v0.3.0-1")   # as uninstall
        finally:
            (lock / "pid").unlink()
            lock.rmdir()
            out, _ = run.communicate(timeout=120)
        self.assertEqual(run.returncode, 2, out)
        self.assertIn("v0.3.0 is not installed", out)
        self.assertIn("the default was not changed", out)
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        self.assertFalse(lock.exists())

    def test_a_lock_folder_that_cannot_be_made_is_its_own_message(self):
        """Reported as a running install, after the whole wait
        (and the wait was 2 s a try, not 0.2)."""
        if os.geteuid() == 0:
            self.skipTest("a folder's mode does not stop uid 0")
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.versions.chmod(0o555)
        try:
            for run in (lambda: self.run_tjs("uninstall", "v0.3.0", "--yes"),
                        lambda: self.installer("--default", "v0.3.0"),
                        lambda: self.default("v0.3.0"),
                        lambda: self.installer("--add", "v0.1.0")):
                r = run()
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"lock folder {self.versions}/.", r.stderr)
                self.assertIn("cannot be made (", r.stderr)
                self.assertIn("ermission denied", r.stderr)
                self.assertNotIn("nother install", r.stderr)
                self.assertNotIn("waiting", r.stdout)
        finally:
            self.versions.chmod(0o755)
        self.assertTrue(b.is_dir())
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        # A number of tries that is no number: refused, in one line.
        for run in (lambda: self.installer("--default", "v0.3.0",
                                           TAXJSON_STATE_WAIT="soon"),
                    lambda: self.run_tjs("uninstall", "v0.3.0", "--yes",
                                         TAXJSON_STATE_WAIT="soon")):
            r = run()
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("TAXJSON_STATE_WAIT=soon is not a number", r.stderr)
        self.assertTrue(b.is_dir())
        # The 0.2 s a holder with no name yet is waited for count among
        # the tries (they were 2 s a try on top of them).
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn("i=$((i + 1 + LOCK_SLEPT))", text)

    def test_shims_a_newer_installer_wrote_are_left(self):
        """An older installer wrote over newer shims."""
        a, = self.install("v0.2.0")
        newer = re.sub(r"# shim-api: \d+\n", "# shim-api: 99\n", SHIM)
        for exe in (a / "bin").iterdir():
            exe.write_text(newer + "# a newer installer's\n")
        for run in (lambda: self.run_tjs("install", "v0.2.0"),
                    lambda: self.installer("--default", "v0.2.0")):
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("v0.2.0: its launcher scripts", r.stdout)
            self.assertIn("were written by a newer installer (shim-api 99; "
                          "this one writes", r.stdout)
            for exe in (a / "bin").iterdir():
                self.assertEqual(exe.read_text(),
                                 newer + "# a newer installer's\n")
        # A lower number, or none, is written again.
        for old in (re.sub(r"# shim-api: \d+\n", "# shim-api: 3\n", SHIM),
                    re.sub(r"# shim-api: \d+\n", "", SHIM)):
            (a / "bin" / "tjs").write_text(old)
            r = self.run_tjs("install", "v0.2.0")
            self.assertEqual((a / "bin" / "tjs").read_text(), SHIM)

    def test_a_path_without_the_version_commands_is_never_the_manager(self):
        """Any program that was there was recorded, and kept:
        an old-layout tjs would have been handed `tjs default`."""
        old = self.d / "old-layout" / "tjs"
        old.parent.mkdir()
        log = self.d / "asked.log"
        old.write_text(
            "#!/bin/sh\n"
            f'echo "$PWD|$*|${{TAXJSON_VERSIONS_DIR-unset}}" >> "{log}"\n'
            'echo "tjs: error: argument COMMAND: invalid choice: '
            "'default'\" >&2\nexit 2\n")
        old.chmod(0o755)
        for extra in ({"TAXJSON_MANAGER": str(old)},
                      {"PATH": f"{old.parent}:{self.stub}:{SYSTEM_PATH}"}):
            r = self.installer("--add", "v0.2.0",
                               **{"PATH": f"{self.stub}:{SYSTEM_PATH}",
                                  **extra})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("no manager tjs recorded", r.stdout)
            self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        # It was asked, from /, with nothing of this shell's taxjson
        # variables.
        self.assertEqual(set(log.read_text().splitlines()),
                         {"/|default --help|unset"})
        # A copy's own old manager file naming such a program: not taken.
        a = self.versions / "v0.2.0"
        (a / "bin" / "tjs").write_text(re.sub(r"# shim-api: \d+\n", "", SHIM))
        (a / ".taxjson-manager").write_text(f"{old}\n")
        r = self.installer("--add", "v0.2.0",
                           PATH=f"{self.stub}:{SYSTEM_PATH}")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        # One that has them is recorded.
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")

    def test_an_installed_release_where_ps_has_no_lstart(self):
        """Exit 1 "is installed, but the installer stopped";
        it was exit 0 "already installed"."""
        self.install("v0.2.0")
        before = sorted(p.name for p in self.versions.iterdir())
        fake = self.d / "fakeps"
        fake.mkdir()
        (fake / "ps").write_text("#!/bin/sh\nexit 1\n")
        (fake / "ps").chmod(0o755)
        path = f"{fake}:{self.bin}:{self.stub}:{SYSTEM_PATH}"
        for run in (lambda: self.run_tjs("install", "v0.2.0", PATH=path),
                    lambda: self.installer("--add", "v0.2.0", PATH=path)):
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("v0.2.0 is already installed side by side",
                          r.stdout)
            self.assertIn("the manager was not looked at: there is no ps "
                          "with `-o lstart=` here", r.stdout)
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()),
                         before)
        # A release that is not installed still needs it, and says so.
        r = self.run_tjs("install", "v0.3.0", PATH=path)
        self.assertEqual(r.returncode, 1)
        self.assertIn("need a ps with `-o lstart=`", r.stderr)

    def test_compare_versions_default_with_a_damaged_default_file(self):
        """The tjs on PATH was taken for the default."""
        from taxjson.lib import compare_versions as cv
        a, = self.install("v0.2.0")
        env = self.env()
        # No default's file at all: the tjs on PATH outside a use (the
        # old layout).
        exe, bindir, use, _inst = cv._default_side(env)
        self.assertEqual((exe, bindir, use), (self.tjs, None, None))
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.assertEqual(cv._default_side(env)[2], "v0.2.0")
        for text in ("v0.2.0\r\n", "v0.2.0", "\n", "nonsense\n",
                     "v0.2.0\nv0.3.0\n"):
            self.pointer.write_bytes(text.encode())
            with self.subTest(text=text), \
                    self.assertRaises(cv.CompareVersionsError) as cm:
                cv._default_side(env)
            self.assertIn("is damaged", cm.exception.text)
            self.assertIn("tjs default vX.Y.Z", cm.exception.details[0])



# -------------------- a version command on a line; broken copies; the installer
# One table for the shim and for lib/versions first_kind: a line,
# and whose it is by its FIRST command word. Nothing later is looked at.
FIRST = (
    # a version command first: the manager's
    (("versions",), "manager"), (("install", "v0.3.0"), "manager"),
    (("default",), "manager"), (("uninstall", "v0.3.0", "--yes"), "manager"),
    (("use", "--emit"), "manager"), (("upgrade",), "manager"),
    (("channels", "all"), "manager"), (("promote", "v0.3.0"), "manager"),
    (("install", "--help"), "manager"), (("versions", "--", "sum"), "manager"),
    (("versions", "default"), "manager"),
    (("compare-versions", "v0.2.0", "default"), "manager"),
    # ... after the global options that take a folder, in every spelling
    (("-C", "x", "versions"), "manager"), (("-Cx", "versions"), "manager"),
    (("--dir", "x", "versions"), "manager"),
    (("--dir=x", "versions"), "manager"),
    (("--di", "x", "versions"), "manager"), (("--d", "x", "versions"), "manager"),
    (("--di=x", "versions"), "manager"), (("--d=x", "versions"), "manager"),
    (("-C", "help", "uninstall", "v0.3.0"), "manager"),
    (("--di", "help", "uninstall", "v0.3.0", "--yes"), "manager"),
    (("-C", "install", "--dir", "use", "versions"), "manager"),
    # anything else first: the copy's, whatever stands later
    ((), "copy"), (("sum",), "copy"), (("help",), "copy"),
    (("help", "install"), "copy"), (("help", "--", "versions"), "copy"),
    (("help", "--all", "--", "versions"), "copy"),
    (("checklist", "--done", "install"), "copy"),
    (("checklist", "--only", "install"), "copy"),
    (("sum", "default"), "copy"), (("run", "--account", "default"), "copy"),
    (("compare", "--save", "default"), "copy"), (("init", "default"), "copy"),
    (("help", "sum", "install"), "copy"), (("explain", "promote"), "copy"),
    (("tax-logic", "--country", "canada", "uninstall", "v0.3.0", "--yes"),
     "copy"),
    (("sum", "--", "versions"), "copy"), (("-C", "use", "sum"), "copy"),
    (("--dir", "default", "sum"), "copy"),
    # not told with certainty: not a version command
    (("--", "versions"), "copy"), (("", "versions"), "copy"),
    (("-h", "versions"), "copy"), (("--help", "versions"), "copy"),
    (("--version", "versions"), "copy"), (("--versio", "versions"), "copy"),
    (("-x", "versions"), "copy"), (("--dirx", "x", "versions"), "copy"),
    (("--dire=x", "versions"), "copy"), (("-", "versions"), "copy"),
    (("versio",), "copy"), (("Versions",), "copy"), (("-C",), "copy"),
    (("--dir", "versions"), "copy"), (("-C", "x"), "copy"),
)


class _Pinned(_Installed):
    """Copies that run this tree's code (pinned copies), a stand-in
    manager, and the versions folder's state."""

    def stub_manager(self):
        mgr = self.d / "manager" / "tjs"
        mgr.parent.mkdir()
        mgr.write_text(_MANAGER)
        mgr.chmod(0o755)
        return mgr

    def files(self):
        """The versions folder as it is: the copies, the two pointers."""
        return (sorted(p.name for p in self.versions.iterdir()
                       if p.name.startswith("v")),
                self.pointer.read_text() if self.pointer.exists() else None,
                (self.versions / vs.MANAGER_PTR).read_text())

    def pinned(self):
        """v0.6.0 and v0.7.0: releases that carry this tree's code, their
        copies running it (pinned copies); v0.7.0 the default and the
        manager; v0.3.0 a release that has nothing of it."""
        self.real_release("v0.6.0")
        self.real_release("v0.7.0")
        plain, c6, c7 = self.install("v0.3.0", "v0.6.0", "v0.7.0")
        self.realify(c6)
        self.realify(c7)
        self.assertEqual(self.default("v0.7.0").returncode, 0)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.7.0\n")
        return plain, c6, c7


class TestVersionCommandsAndBrokenCopies(_Pinned):
    def test_the_shim_looks_at_the_first_command_word_only(self):
        """The shell refused documented
        lines (`tjs compare-versions v0.2.0 default`, `tjs checklist
        --done install`). It decides one thing now: is the first command
        word a version command."""
        old = self.fake_copy("v0.2.0", manager=self.stub_manager())
        r = self.installer("--default", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        e = self.env()
        for how, exe in (("shim", old / "bin" / "tjs"),
                         ("launcher", self.launchers / "tjs"),
                         ("taxjson", old / "bin" / "taxjson")):
            for argv, kind in FIRST:
                with self.subTest(how=how, argv=argv):
                    self.assertEqual(vs.first_kind(argv), kind)
                    r = subprocess.run(
                        [str(exe), *argv], capture_output=True, text=True,
                        env=dict(e, PATH=f"{exe.parent}:{e['PATH']}"),
                        cwd=self.d, stdin=subprocess.DEVNULL)
                    # (the arguments as typed, an empty one too)
                    self.assertEqual(
                        r.stdout.splitlines()[:1],
                        [("manager: " if kind == "manager"
                          else "copy v0.2.0: ") + " ".join(argv)], r.stderr)
                    self.assertEqual(r.returncode, 0)
        # The parser's own notion of the options before a command is the
        # same: where it finds a version command first, so does the rule.
        from taxjson.cli.main import _command_index
        from taxjson.cli.parser import _build_parser
        parser, sub = _build_parser("tjs")
        for argv, kind in FIRST:
            at = _command_index(parser, list(argv), set(sub.choices))
            found = argv[at] if at < len(argv) else None
            if kind == "manager" and "upgrade" not in argv:   # (no command yet)
                self.assertIn(found, vs.MANAGER_CMDS, argv)

    def test_the_version_commands_are_one_list(self):
        """One list (lib/versions MANAGER_CMDS) is what the shim
        hands on, what a pinned copy refuses and what the dispatcher
        guards (compare-versions still reads a project); a command added to the
        parser and not to the list fails here."""
        from taxjson.cli import main as cli_main
        from taxjson.cli.parser import _build_parser
        _p, sub = _build_parser("tjs")
        # Every command the version commands' module registers, and the
        # two release commands the manager runs for every copy.
        registered = {name for name, sp in sub.choices.items()
                      if sp.get_default("func").__module__
                      == "taxjson.cli.versions"}
        self.assertEqual(registered,
                         set(vs.MANAGER_CMDS) - {"channels", "promote"})
        self.assertLessEqual({"channels", "promote"}, set(sub.choices))
        # The shim's two lists are that list, word for word.
        lists = re.findall(r"^\s+(install\|(?:[a-z-]+\|)*[a-z-]+)\)", SHIM,
                           re.M)
        self.assertEqual(lists, ["|".join(vs.MANAGER_CMDS)] * 2)
        # Only compare-versions reads a project and keeps its guards.
        self.assertLessEqual(set(vs.MANAGER_CMDS) - {"compare-versions"},
                             set(cli_main._RELEASE_CMDS))
        self.assertNotIn("compare-versions", cli_main._RELEASE_CMDS)
        # The invariant is written at the rule, in both halves.
        self.assertIn("Every\n# release up to v3.3.0 has no version command",
                      SHIM)
        # (Python 3.13 strips a docstring's indentation: by its words)
        self.assertIn("no release up to v3.3.0 has a version command",
                      " ".join(vs.pinned_may_run.__doc__.split()))

    def test_a_pinned_copy_stops_a_version_command_anywhere_on_a_line(self):
        """A
        version command later in a line reaches the copy; a copy that has
        the version commands refuses it with its own parser, whatever the
        line's shape, and nothing is changed."""
        plain, c6, c7 = self.pinned()
        before = self.files()
        e = self.env()
        lines = (
            ("tax-logic", "--country", "canada", "uninstall", "v0.3.0",
             "--yes"),
            ("tax-logic", "--ids", "versions"),
            ("tax-logic", "--ids", "--", "default", "v0.6.0"),
            ("help", "--", "uninstall", "v0.3.0", "--yes"),
            ("help", "--", "versions"),
            ("help", "--all", "--", "versions"),
            ("help", "--", "use", "v0.6.0"),
            ("tax-logic", "--ids", "install", "v0.2.0"),
            ("tax-logic", "--ids", "--", "channels"),
        )
        # In a shell on v0.6.0 (a copy, not the manager), through the
        # launcher (the default, v0.7.0: the manager itself, reached as a
        # copy), and typed to either by its path.
        for how, exe in (("shell on v0.6.0", c6 / "bin" / "tjs"),
                         ("launcher", self.launchers / "tjs"),
                         ("v0.6.0 by path", c6 / "venv" / "bin" / "tjs"),
                         ("v0.7.0 by path", c7 / "venv" / "bin" / "tjs")):
            for argv in lines:
                with self.subTest(how=how, argv=argv):
                    self.assertEqual(vs.first_kind(argv), "copy")
                    r = subprocess.run(
                        [str(exe), *argv], capture_output=True, text=True,
                        env=dict(e, PATH=f"{exe.parent}:{e['PATH']}"),
                        cwd=self.d, stdin=subprocess.DEVNULL)
                    self.assertEqual((r.returncode, r.stdout), (2, ""),
                                     r.stderr)
                    self.assertIn("is a version command, and it is not alone "
                                  "on this line", r.stderr)
                    self.assertIn("Nothing was run.", r.stderr)
                    self.assertEqual(self.files(), before)
        # A version command typed alone to a copy that is not the
        # manager, by its path: the manager's, said.
        r = subprocess.run([str(c6 / "venv" / "bin" / "tjs"), "uninstall",
                            "v0.3.0", "--yes"], capture_output=True,
                           text=True, env=e, cwd=self.d)
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("`uninstall` is a version command: the manager runs it",
                      r.stderr)
        self.assertEqual(self.files(), before)
        # What is no version command is not refused: help of one, the
        # help page, the version, a value spelled like one.
        for argv, needle in ((("help", "install"), "usage: tjs install"),
                             (("--help", "versions"), "usage: tjs"),
                             (("-h",), "usage: tjs"),
                             (("help", "uninstall"), "usage: tjs uninstall")):
            for exe in (c6 / "bin" / "tjs", self.launchers / "tjs"):
                r = subprocess.run([str(exe), *argv], capture_output=True,
                                   text=True, env=e, cwd=self.d)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(needle, r.stdout)
        r = subprocess.run([str(c6 / "bin" / "tjs"), "--version"],
                           capture_output=True, text=True, env=e, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stderr)
        # The documented lines reach the copy and are judged there as
        # what they are (here: outside a project, each its own refusal or
        # answer, none the version command's).
        for argv in (("compare-versions", "v0.3.0", "default"),
                     ("checklist", "--done", "install"),
                     ("sum", "--account", "default")):
            r = subprocess.run([str(self.launchers / "tjs"), *argv],
                               capture_output=True, text=True, env=e,
                               cwd=self.d)
            self.assertNotIn("is a version command", r.stderr)
        self.assertEqual(self.files(), before)
        # Alone, through a shim or the launcher, a version command is the
        # manager's and runs: a `--di help uninstall` line is
        # `uninstall` with the folder `help`.
        for exe in (c6 / "bin" / "tjs", self.launchers / "tjs"):
            r = subprocess.run([str(exe), "versions", "--json"],
                               capture_output=True, text=True,
                               env=dict(e, PATH=f"{exe.parent}:{e['PATH']}"),
                               cwd=self.d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["manager"]["version"],
                             "v0.7.0")
        # ... and the manager still refuses one chained with another.
        r = subprocess.run([str(c6 / "bin" / "tjs"), "versions", "--", "sum"],
                           capture_output=True, text=True, env=e, cwd=self.d)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        r = subprocess.run([str(self.launchers / "tjs"), "--di", "help",
                            "uninstall", "v0.3.0", "--yes"],
                           capture_output=True, text=True, env=e, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.3.0 uninstalled", r.stdout)
        self.assertFalse(plain.exists())

    def test_the_callers_git_environment_names_no_repository(self):
        """`GIT_DIR=<another repository>/.git
        bash install.sh --add v0.2.0` set that repository's origin."""
        mine = self.d / "mine"
        self.git(self.d, "init", "-q", "-b", "main", str(mine))
        (mine / "a.txt").write_text("mine\n")
        self.git(mine, "add", "-A")
        self.git(mine, "commit", "-q", "-m", "mine")
        self.git(mine, "remote", "add", "origin",
                 "https://example.invalid/mine.git")

        def state():
            return (self.git(mine, "remote", "get-url", "origin"),
                    self.git(mine, "rev-parse", "HEAD"),
                    self.git(mine, "status", "--porcelain"),
                    self.git(mine, "tag", "-l"),
                    sorted(p.name for p in mine.iterdir()))
        before = state()
        leaked = dict(GIT_DIR=str(mine / ".git"), GIT_WORK_TREE=str(mine),
                      GIT_INDEX_FILE=str(mine / ".git" / "index"),
                      GIT_OBJECT_DIRECTORY=str(mine / ".git" / "objects"),
                      GIT_COMMON_DIR=str(mine / ".git"),
                      GIT_NAMESPACE="x", GIT_PREFIX="sub/",
                      GIT_CEILING_DIRECTORIES=str(self.d),
                      GIT_GRAFT_FILE=str(mine / "grafts"),
                      GIT_SHALLOW_FILE=str(mine / "shallow"),
                      GIT_NO_REPLACE_OBJECTS="1", GIT_REPLACE_REF_BASE="x/")
        # --add, by hand and through tjs install; --default; and an
        # upgrade (no mode option), into a versions folder of its own.
        r = self.installer("--add", "v0.2.0", **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("install", "stable", **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tjs("install", "v0.3.0", **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.installer("--default", "v0.2.0", **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fresh = self.d / "fresh"
        r = self.installer("--channel", "stable",
                           TAXJSON_VERSIONS_DIR=str(fresh),
                           TAXJSON_BIN=str(self.d / "instbin"), **leaked)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((fresh / "default").read_text(), "v0.2.0\n")
        self.assertEqual(state(), before)
        # ... and what was built is what it is without them.
        for copy, tag in ((self.versions / "v0.2.0", "v0.2.0"),
                          (self.versions / "v0.3.0", "v0.3.0"),
                          (fresh / "v0.2.0", "v0.2.0")):
            self.assertEqual(self.git(copy, "describe", "--tags",
                                      "--exact-match"), tag)
            self.assertEqual(self.git(copy, "remote", "get-url", "origin"),
                             str(self.origin))

    def test_every_python_the_installer_starts_is_isolated(self):
        """`python -m venv`, `import venv, ensurepip`
        and `-m pip` ran with the caller's folder first on sys.path: a
        venv.py planted there was imported."""
        # The folder the installer is typed in holds modules named as
        # the ones it runs or imports; each writes a marker when loaded.
        planted = self.d / "planted"
        planted.mkdir()
        marker = self.d / "LOADED"
        for name in ("venv.py", "ensurepip.py", "json.py", "sys.py",
                     "sitecustomize.py"):
            (planted / name).write_text(
                f"open({str(marker)!r}, 'a').write({name!r} + '\\n')\n")
        (planted / "pip").mkdir()
        (planted / "pip" / "__init__.py").write_text(
            f"open({str(marker)!r}, 'a').write('pip\\n')\n")
        (planted / "pip" / "__main__.py").write_text("")
        # The stand-in notes how each Python was started: every start
        # that runs or imports something is isolated (-I), in --add and
        # in the old layout's default mode, a re-run too.
        log = self.d / "py.log"

        def typed(*args, **env):
            return subprocess.run(
                ["bash", str(REPO / "install.sh"), *args],
                capture_output=True, text=True, cwd=planted,
                # (no tjs on PATH: the installer asks none whether it has
                # the version commands; that one is the user's program)
                env=self.env(STUB_PYLOG=str(log), PYTHONPATH=str(planted),
                             PATH=f"{self.stub}:{SYSTEM_PATH}", **env),
                stdin=subprocess.DEVNULL)
        inst = {"TAXJSON_DIR": str(self.d / "inst"),
                "TAXJSON_BIN": str(self.d / "instbin")}
        for args, env in ((("--add", "v0.2.0"), {}),
                          (("--channel", "stable"), inst),
                          (("--channel", "latest", "--without-fetch"), inst),
                          (("--add", "v0.3.0"),
                           {"TAXJSON_PYTHON": str(self.stub / "python3.12")})):
            r = typed(*args, **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(marker.exists())
        starts = [ln.split("|") for ln in log.read_text().splitlines()]
        self.assertGreater(len(starts), 12)
        kinds = {s[2].split()[1] if s[0] == "-I" else s[0] for s in starts}
        self.assertLessEqual({"-c", "-m"}, kinds)
        for first, _cwd, rest in starts:
            self.assertIn(first, ("-I", "--version"), rest)
        # With the real interpreter, isolated as the installer starts
        # it: none of the planted modules loads (without -I they do:
        # the check would see it).
        real = sys.executable
        e = self.env(PYTHONPATH=str(planted))
        for argv in (["-I", "-c", "import venv, ensurepip, json"],
                     ["-I", "-m", "venv", "--help"],
                     ["-I", "-m", "pip", "--version"],
                     ["-I", "-c", "import sys; sys.exit(0 if "
                                  "sys.version_info >= (3, 12) else 1)"]):
            r = subprocess.run([real, *argv], capture_output=True, text=True,
                               cwd=planted, env=e, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(marker.exists())
        subprocess.run([real, "-c", "import venv"], capture_output=True,
                       cwd=planted, env=e, stdin=subprocess.DEVNULL)
        self.assertIn("venv.py", marker.read_text())
        # Every Python start in install.sh is one of the isolated forms.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        runs = re.findall(r'"\$(?:PY|VPY|c|TAXJSON_PYTHON|DIR/venv/bin/python)"'
                          r' (-\S+)', text)
        self.assertGreater(len(runs), 15)
        self.assertEqual(set(runs), {"-I", "--version"})

    def test_the_page_has_a_text_for_every_state_of_the_default(self):
        """A default that is set and broken read
        "none set (tjs default vX.Y.Z)"."""
        import shutil
        a, b = self.install("v0.2.0", "v0.3.0")
        seen = {}

        def look():
            st = self.listed()
            state = st["default"]["state"]
            seen[state] = re.search(r"(?m)^  default: +(.*)$",
                                    self.run_tjs("versions").stdout).group(1)
            return state
        self.assertEqual(look(), "unset")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        self.assertEqual(look(), "ok")
        shutil.rmtree(b / "venv")
        self.assertEqual(look(), "broken")
        shutil.rmtree(b)
        self.assertEqual(look(), "missing")
        self.assertEqual(seen, {
            "unset": "none set (tjs default vX.Y.Z)", "ok": "v0.3.0",
            "broken": "v0.3.0, broken (tjs install v0.3.0 builds it again)",
            "missing": "v0.3.0, not installed"})
        # Every state the JSON can give has its text (and docs/commands.md
        # names each of them for `tjs default --json`).
        self.assertEqual(set(vs.DEFAULT_SAID), set(seen))
        src = (REPO / "src" / "taxjson" / "lib" / "versions.py").read_text()
        states = set(re.findall(r'state="(\w+)"', src)) | set(
            re.findall(r'default\["state"\] = "(\w+)"', src)) | set(
            re.findall(r'"state": "(\w+)",\n\s+"in_use"', src))
        self.assertEqual(states, set(vs.DEFAULT_SAID))
        doc = (REPO / "docs" / "commands.md").read_text(encoding="utf-8")
        entry = doc[doc.index("#### tjs default"):doc.index(
            "#### tjs uninstall")]
        for state in vs.DEFAULT_SAID:
            self.assertIn(f'`"{state}"`', entry)

    def test_a_broken_copy_is_built_again_in_place(self):
        """`tjs install vX`
        of a broken copy said "in the way"; uninstall refused the
        default: a dead end. It is the same release tag: built again in
        place, also when it is the default."""
        import shutil
        a, = self.install("v0.2.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        shutil.rmtree(a / "venv")
        st = self.listed()
        self.assertEqual((st["versions"][0]["state"], st["default"]["state"]),
                         ("broken", "broken"))
        self.assertIn("v0.2.0 is not usable (marked as installed, but "
                      "venv/bin/tjs is gone): tjs install v0.2.0 builds it "
                      "again in place", " ".join(st["problems"]))
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.2\.0  broken$")
        # The launcher: a message, exit 2 (never the shell's "not
        # found"), naming the same command.
        for name in ("tjs", "taxjson"):
            r = self.launch("sum", name=name)
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertIn("this copy of v0.2.0 is broken: its program is "
                          "gone", r.stderr)
            self.assertIn("Build it again in place: tjs install v0.2.0",
                          r.stderr)
        for run in (lambda: self.default("v0.2.0"),
                    lambda: self.run_tjs("use", "--emit", "v0.2.0")):
            r = run()
            self.assertEqual(r.returncode, 2)
            self.assertIn("tjs install v0.2.0 builds it again in place",
                          r.stderr)
        # ... and that command works, typed as the message has it (the
        # launcher hands it to the manager).
        self.piplog.write_text("")
        r = self.launch("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is installed but broken", r.stdout)
        self.assertIn("built again in place, the same release", r.stdout)
        self.assertIn(f"-e {a}", self.piplog.read_text())
        self.assertEqual(self.pointer.read_text(), "v0.2.0\n")
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        self.assertEqual(self.listed(PATH=f"{self.launchers}:"
                                          f"{self.env()['PATH']}")["problems"],
                         [])
        # Only its launcher scripts gone: written again, nothing built,
        # no network (offline).
        shutil.rmtree(a / "bin")
        row = self.listed()["versions"][0]
        self.assertEqual(row["state"], "broken")
        r = self.launch("sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("the default taxjson, v0.2.0, is broken: its bin/ "
                      "folder is gone", r.stderr)
        self.assertIn(f"Build this one again in place: {self.tjs} install "
                      f"v0.2.0", r.stderr)
        self.piplog.write_text("")
        r = self.run_tjs("install", "v0.2.0", TAXJSON_OFFLINE="1",
                         TAXJSON_REPO=str(self.d / "no-repo"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("its bin/ folder (the launcher scripts) is gone: "
                      "written again", r.stdout)
        self.assertEqual(self.piplog.read_text(), "")
        self.assertEqual((a / "bin" / "tjs").read_text(), SHIM)
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        # A broken copy that is not the default can also be uninstalled.
        b, = self.install("v0.3.0")
        shutil.rmtree(b / "venv")
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_broken_manager_names_a_program_that_works(self):
        """The default and the manager
        one copy, broken: every message named `tjs ...`, which the gone
        manager could not run; a copy that has the commands was there."""
        import shutil
        plain, c6, c7 = self.pinned()
        e = self.env()
        e["PATH"] = f"{self.launchers}:{e['PATH']}"

        def typed(line):
            """A line as a message printed it, typed to a shell."""
            return subprocess.run(["/bin/bash", "-c", line],
                                  capture_output=True, text=True, env=e,
                                  cwd=self.d, stdin=subprocess.DEVNULL)
        # Its venv gone.
        shutil.rmtree(c7 / "venv")
        r = typed("tjs sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("Build it again in place: tjs install v0.7.0", r.stderr)
        r = typed("tjs install v0.7.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is run by the manager tjs, and it is gone", r.stderr)
        named = f"{c6}/venv/bin/tjs"
        self.assertIn(f"Type the command to {named} (it has the version "
                      f"commands); `{named} install v0.6.0` records the "
                      f"manager again", r.stderr)
        # Each of the two lines it names works.
        r = typed(f"{named} install v0.6.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.6.0 now runs the version commands", r.stdout)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.6.0\n")
        r = typed("tjs install v0.7.0")         # ... as the first message said
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("built again in place, the same release", r.stdout)
        self.assertEqual(typed("tjs sum").stdout, "copy v0.7.0: sum\n")
        st = self.listed(PATH=e["PATH"])
        self.assertEqual(st["problems"], [])
        self.assertEqual(st["default"]["state"], "ok")
        # The same command typed to the named copy at once, without the
        # manager recorded again first: it runs it too.
        self.realify(c7)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.7.0\n")
        shutil.rmtree(c7 / "venv")
        r = typed(f"{named} install v0.7.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(typed("tjs sum").stdout, "copy v0.7.0: sum\n")
        # The only copy with the commands, the default and the
        # manager, its bin/ gone.
        self.realify(c7)
        r = typed("tjs uninstall v0.6.0 --yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(c6.exists())
        shutil.rmtree(c7 / "bin")
        r = typed("tjs sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("the default taxjson, v0.7.0, is broken: its bin/ "
                      "folder is gone", r.stderr)
        lines = [ln.split(": ", 1)[1] for ln in r.stderr.splitlines()
                 if ln.startswith("  ") and "/venv/bin/tjs" in ln]
        self.assertEqual(lines, [f"{c7}/venv/bin/tjs versions",
                                 f"{c7}/venv/bin/tjs default vX.Y.Z",
                                 f"{c7}/venv/bin/tjs install v0.7.0"])
        r = typed(lines[0])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("tjs install v0.7.0 builds it again in place", r.stdout)
        r = typed(lines[2])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("written again", r.stdout)
        self.assertEqual(typed("tjs versions --json").returncode, 0)
        # No copy has the commands and none is recorded: the installer.
        shutil.rmtree(c7 / "src")
        (self.versions / vs.MANAGER_PTR).write_text(f"{self.d}/gone/tjs\n")
        r = typed("tjs versions")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("no installed copy has the version commands", r.stderr)
        self.assertIn("https://taxjson.com/install.sh", r.stderr)

    def test_a_pointer_file_that_cannot_be_read_is_damaged_not_absent(self):
        """`chmod 000 default`: "none set" with no `! ` line, the
        default's copy uninstalled, compare-versions on the tjs of PATH,
        and the shell's own "cannot open" line from the launcher."""
        if os.geteuid() == 0:
            self.skipTest("a file's mode does not stop uid 0")
        from taxjson.lib import compare_versions as cv
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        self.pointer.chmod(0)
        try:
            self.assertEqual(vs._pointer(vs.DEFAULT_FILE, self.env()), "")
            st = self.listed()
            self.assertEqual(st["default"]["state"], "unset")
            self.assertIn("is damaged", " ".join(st["problems"]))
            for tag in ("v0.2.0", "v0.3.0"):
                r = self.run_tjs("uninstall", tag, "--yes")
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("is damaged or cannot be read", r.stderr)
            self.assertTrue(a.is_dir() and b.is_dir())
            with self.assertRaises(cv.CompareVersionsError) as cm:
                cv._default_side(self.env())
            self.assertIn("is damaged", cm.exception.text)
            r = self.launch("sum")
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertEqual(r.stderr.splitlines()[0],
                             f"tjs: error: no default taxjson is set "
                             f"({self.pointer})")
            self.assertNotIn("annot open", r.stderr)
            self.assertNotIn("ermission denied", r.stderr)
            # The manager's file the same way, in a copy's shim.
            (self.versions / vs.MANAGER_PTR).chmod(0)
            r = subprocess.run([str(a / "bin" / "tjs"), "versions"],
                               capture_output=True, text=True, env=self.env(),
                               cwd=self.d)
            self.assertEqual((r.returncode, r.stdout), (2, ""))
            self.assertNotIn("ermission denied", r.stderr)
            self.assertEqual(vs.manager(self.env())["state"], "unset")
            self.assertIn(f"{self.versions / vs.MANAGER_PTR} is damaged",
                          " ".join(self.listed()["problems"]))
        finally:
            self.pointer.chmod(0o644)
            (self.versions / vs.MANAGER_PTR).chmod(0o644)

    def test_a_copy_the_repository_no_longer_has_as_a_release(self):
        """A tag turned lightweight on the same commit, and main
        rewound below a release: the installed copy kept `←beta ←latest`
        with no `! ` line."""
        a, b = self.install("v0.2.0", "v0.3.0")
        row = self.listed()["versions"][0]
        self.assertEqual((row["remote"], row["channels"]),
                         ("ok", ["beta", "latest"]))
        commit = self.git(self.dev, "rev-parse", "v0.3.0^{commit}")
        # The annotated tag is replaced by a lightweight one, same commit.
        self.git(self.dev, "tag", "-f", "v0.3.0", commit)
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not an annotated release tag", r.stderr)

        def said():
            st = self.listed()
            row = st["versions"][0]
            mine = [p for p in st["problems"] if p.startswith("v0.3.0:")]
            return row["remote"], row["channels"], mine
        remote, marks, mine = said()
        self.assertEqual((remote, marks), ("unreleased", []))
        self.assertEqual(len(mine), 1, mine)
        self.assertIn("is no release any more (not an annotated tag on the "
                      "main branch's history)", mine[0])
        self.assertRegex(self.run_tjs("versions").stdout,
                         r"(?m)^  v0\.3\.0  not a release now$")
        # (the copy is the release as it was installed: still usable)
        self.assertEqual(self.run_tjs("use", "--emit", "v0.3.0").returncode, 0)
        # Annotated again, and main rewound below it.
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "taxjson v0.3.0",
                 commit)
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(said()[:2], ("ok", ["beta", "latest"]))
        below = self.git(self.dev, "rev-parse", "v0.2.0^{commit}")
        self.git(self.dev, "push", "-q", "-f", "origin", f"{below}:main")
        r = self.run_tjs("install", "latest")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        remote, marks, mine = said()
        self.assertEqual((remote, marks), ("unreleased", []))
        self.assertEqual(len(mine), 1, mine)
        self.assertEqual(self.listed()["versions"][1]["remote"], "ok")

    def test_the_manager_probe_wants_the_commands_own_answer_in_time(self):
        """Any program that exits 0 for `default --help` was
        recorded, and one that never answers held the run for good."""
        silent = self.d / "silent" / "tjs"
        liar = self.d / "liar" / "tjs"
        slow = self.d / "slow" / "tjs"
        hold = self.d / "hold"
        hold.write_text("")
        for exe, body in (
                (silent, "exit 0\n"),
                (liar, 'echo "usage: tjs [-h] COMMAND"; echo default; '
                       "exit 0\n"),
                # (it answers right, after the installer stopped waiting)
                (slow, f'while [ -e "{hold}" ]; do /bin/sleep 0.2; done\n'
                       'echo "usage: tjs default [-h]"\n')):
            exe.parent.mkdir()
            exe.write_text("#!/bin/sh\n" + body)
            exe.chmod(0o755)
        try:
            for exe in (silent, liar, slow):
                r = self.installer("--add", "v0.2.0",
                                   TAXJSON_MANAGER=str(exe),
                                   PATH=f"{self.stub}:{SYSTEM_PATH}")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("no manager tjs recorded", r.stdout)
                self.assertFalse((self.versions / vs.MANAGER_PTR).exists())
        finally:
            hold.unlink()
        self.assertFalse((self.versions / ".state.lock").exists())
        # The one that answers as `tjs default --help` does is recorded.
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         f"{self.tjs}\n")
        # Ten seconds, by the script's own count, and no `timeout` tool.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        body = text[text.index("\nhas_commands() {"):text.index(
            "\n# mgr_path_ok PATH")]
        self.assertIn('[ "$i" -lt 50 ]; do sleep 0.2', body)
        self.assertNotIn("timeout ", body)



# ------------- the guard without .git; a rebuild that fails; git and Python
class TestGuardRebuildAndInstallerEnvironment(_Pinned):
    def test_a_copy_without_its_git_folder_is_still_a_copy(self):
        """`.git` moved away, `running_pinned` said
        None and the guard was off: a chained uninstall ran in the copy."""
        plain, c6, c7 = self.pinned()
        before = self.files()
        e = self.env()
        line = ("tax-logic", "--country", "canada", "--ids", "--",
                "uninstall", "v0.3.0", "--yes")

        def run(exe, *argv):
            return subprocess.run(
                [str(exe), *argv], capture_output=True, text=True,
                env=dict(e, PATH=f"{exe.parent}:{e['PATH']}"), cwd=self.d,
                stdin=subprocess.DEVNULL)

        def refused(r):
            self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
            self.assertIn("is a version command", r.stderr)
            self.assertEqual(self.files(), before)
        refused(run(c6 / "bin" / "tjs", *line))
        os.rename(c6 / ".git", c6 / ".git-aside")
        self.assertEqual(self.listed()["versions"][1]["checkout"], "unknown")
        refused(run(c6 / "bin" / "tjs", *line))
        refused(run(c6 / "venv" / "bin" / "tjs", *line))
        refused(run(c6 / "venv" / "bin" / "tjs", "uninstall", "v0.3.0",
                    "--yes"))
        os.rename(c6 / ".git-aside", c6 / ".git")
        # The marker a link to a file that says the version: one rule for
        # the shell and Python: no marker. The shim and the launcher do
        # not run the copy, it is not listed as installed; typed by its
        # path, its program is still held to the copy's rule.
        marker = c6 / ch.PINNED_MARKER
        (self.d / "marker").write_text(marker.read_text())
        marker.unlink()
        marker.symlink_to(self.d / "marker")
        r = run(c6 / "bin" / "tjs", "sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is not an installed side-by-side copy", r.stderr)
        self.assertEqual(vs.copy_state(c6, "v0.6.0")[0], "foreign")
        r = run(c6 / "venv" / "bin" / "tjs", "tax-logic", "--ids", "--",
                "default", "v0.6.0")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is a version command", r.stderr)
        self.assertEqual(self.pointer.read_text(), "v0.7.0\n")
        # The same for the default's marker, in the launcher.
        r = self.installer("--default", "v0.6.0")
        self.assertEqual(r.returncode, 2)
        marker.unlink()
        marker.write_text("v0.6.0\n")
        self.assertEqual(self.default("v0.6.0").returncode, 0)
        marker.unlink()
        marker.symlink_to(self.d / "marker")
        r = self.launch("sum")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("is not installed any more", r.stderr)

    def test_in_a_copy_a_line_that_starts_with_no_command(self):
        """`tjs explain promote` in a copy got the
        guard's "`promote` is a version command", not the parser's
        "invalid choice: 'explain'" (a stub copy hid it)."""
        plain, c6, c7 = self.pinned()
        before = self.files()
        e = self.env()
        for exe in (c6 / "bin" / "tjs", self.launchers / "tjs",
                    c6 / "venv" / "bin" / "tjs"):
            for argv, word in ((("explain", "promote"), "explain"),
                               (("holdings", "default"), "holdings"),
                               (("", "versions"), ""),
                               (("nonsense", "--", "uninstall", "v0.3.0",
                                 "--yes"), "nonsense")):
                with self.subTest(exe=exe, argv=argv):
                    r = subprocess.run(
                        [str(exe), *argv], capture_output=True, text=True,
                        env=dict(e, PATH=f"{exe.parent}:{e['PATH']}"),
                        cwd=self.d, stdin=subprocess.DEVNULL)
                    self.assertEqual((r.returncode, r.stdout), (2, ""))
                    self.assertIn(f"invalid choice: '{word}'", r.stderr)
                    self.assertNotIn("is a version command", r.stderr)
                    self.assertEqual(self.files(), before)
        # `--` and an unknown option before a version command are no such
        # word: the parser would go on to the command, so the guard speaks.
        for argv in (("--", "versions"), ("--", "uninstall", "v0.3.0",
                                          "--yes")):
            r = subprocess.run([str(c6 / "bin" / "tjs"), *argv],
                               capture_output=True, text=True, env=e,
                               cwd=self.d, stdin=subprocess.DEVNULL)
            self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
            self.assertIn("is a version command", r.stderr)
            self.assertEqual(self.files(), before)

    def test_a_rebuild_that_cannot_go_on_leaves_the_broken_copy(self):
        """`tjs install vX` of a broken copy removed
        the folder first and asked afterwards: a withdrawn release, an
        unreachable remote or a failed build left nothing."""
        import shutil
        a, b = self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.3.0").returncode, 0)
        (b / "notes-of-mine.txt").write_text("mine\n")
        shutil.rmtree(b / "venv")

        def held():
            return sorted(p.name for p in b.iterdir())
        before = held()
        self.assertIn("notes-of-mine.txt", before)

        def as_it_was(r, code, needle):
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
            self.assertIn(needle, r.stderr)
            self.assertEqual(held(), before)
            self.assertEqual((b / "notes-of-mine.txt").read_text(), "mine\n")
            self.assertEqual(self.git(b, "describe", "--tags",
                                      "--exact-match"), "v0.3.0")
            st = self.listed()
            self.assertEqual((st["versions"][0]["state"],
                              st["default"]["state"]), ("broken", "broken"))
            self.assertEqual(self.pointer.read_text(), "v0.3.0\n")
            self.assertEqual(sorted(p.name for p in self.versions.iterdir()
                                    if p.name.startswith((".rebuild", ".v"))),
                             [])
        # The build fails half way: the broken copy is moved back.
        r = self.run_tjs("install", "v0.3.0", STUB_SAYS="0.0.0")
        as_it_was(r, 1, "the package built is not v0.3.0")
        self.assertIn("v0.3.0 was not built again: the broken copy is back "
                      "as it was", r.stderr)
        self.assertIn("is as it was, broken", r.stderr)
        self.assertNotIn("Nothing is left of it", r.stderr)
        # The remote unreachable: nothing was moved at all.
        gone = self.d / "origin-away.git"
        self.origin.rename(gone)
        r = self.run_tjs("install", "v0.3.0")
        as_it_was(r, 1, "Could not read the releases")
        r = self.installer("--add", "v0.3.0")
        as_it_was(r, 1, "Could not read the releases")
        gone.rename(self.origin)
        # A Python the release cannot use: asked before anything moves.
        r = self.installer("--add", "v0.3.0",
                           TAXJSON_PYTHON=str(self.d / "no-python"))
        as_it_was(r, 1, "is not a program")
        # Withdrawn upstream meanwhile: refused, the copy left.
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.3.0")
        r = self.run_tjs("install", "v0.3.0")
        as_it_was(r, 1, "There is no release v0.3.0")
        self.assertIn(f"The broken copy is left as it was: {b}", r.stderr)
        # The cause gone, a later run mends it. The file of the user's
        # that the broken folder held is not removed unsaid: that folder
        # is kept aside, named.
        self.git(self.dev, "push", "-q", "origin", "refs/tags/v0.3.0")
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launch("sum").stdout, "copy v0.3.0: sum\n")
        self.assertNotIn("notes-of-mine.txt", held())
        kept = [p for p in self.versions.iterdir()
                if p.name.startswith(".kept-v0.3.0.")]
        self.assertEqual([p.name for p in kept], [".kept-v0.3.0.1"])
        self.assertEqual(len(kept), 1)
        self.assertIn("the broken folder of v0.3.0 held files that are not "
                      "the release's", r.stdout)
        self.assertIn("?? notes-of-mine.txt", r.stdout)
        self.assertIn(f"It is kept as {kept[0]}: yours to look at and "
                      f"remove", r.stdout)
        self.assertEqual((kept[0] / "notes-of-mine.txt").read_text(), "mine\n")
        # (not a copy: not listed, and uninstall leaves it)
        self.assertEqual([v["version"] for v in self.listed()["versions"]],
                         ["v0.3.0", "v0.2.0"])
        # With nothing but the release in it, the broken folder goes.
        shutil.rmtree(kept[0])
        shutil.rmtree(a / "venv")
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("kept as", r.stdout)
        self.assertEqual([p.name for p in self.versions.iterdir()
                          if p.name.startswith((".rebuild", ".kept"))], [])
        # A rebuild killed half way (the copy aside, a half-made folder
        # in its place, the lock a dead run's): the next run puts the
        # copy back first.
        shutil.rmtree(a / "venv")
        aside = self.versions / ".rebuild-v0.2.0"
        a.rename(aside)
        (a / ".git").mkdir(parents=True)
        (a / ch.BUILDING_MARKER).write_text("v0.2.0\n")
        r = self.run_tjs("install", "v0.2.0", STUB_SAYS="0.0.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("a rebuild of v0.2.0 was stopped half way", r.stdout)
        self.assertEqual((a / ch.PINNED_MARKER).read_text(), "v0.2.0\n")
        self.assertFalse(aside.exists())
        self.assertEqual(self.run_tjs("install", "v0.2.0").returncode, 0)

    def test_git_configuration_given_in_the_environment_is_kept(self):
        """GIT_CONFIG_COUNT and GIT_CONFIG_PARAMETERS
        were cleared with what names a repository: a remote reached only
        through a url.insteadOf given this way was not reached."""
        named = "tj:repo.git"
        how = ({"GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{self.origin}.insteadOf",
                "GIT_CONFIG_VALUE_0": named},
               {"GIT_CONFIG_PARAMETERS":
                    f"'url.{self.origin}.insteadOf={named}'"})
        for n, given in enumerate(how):
            vdir = self.d / f"versions{n}"
            env = dict(given, TAXJSON_REPO=named,
                       TAXJSON_VERSIONS_DIR=str(vdir),
                       PATH=f"{self.stub}:{SYSTEM_PATH}")
            r = self.installer("--add", "stable", **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((vdir / "v0.2.0" / ch.PINNED_MARKER).is_file())
            r = self.run_tjs("install", "v0.3.0", **dict(env, PATH=(
                f"{self.bin}:{self.stub}:{SYSTEM_PATH}")))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # An upgrade (no mode option) reaches it the same way.
            fresh = self.d / f"fresh{n}"
            r = self.installer("--channel", "stable",
                               TAXJSON_BIN=str(self.d / f"instbin{n}"),
                               **dict(env, TAXJSON_VERSIONS_DIR=str(fresh)))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.git(fresh / "v0.2.0", "describe", "--tags",
                                      "--exact-match"), "v0.2.0")
            self.assertEqual((fresh / "default").read_text(), "v0.2.0\n")
        # Without it that name reaches nothing (the test would see a
        # configuration that leaked from elsewhere).
        r = self.installer("--add", "v0.2.0", TAXJSON_REPO=named,
                           TAXJSON_VERSIONS_DIR=str(self.d / "versions9"))
        self.assertEqual(r.returncode, 1)
        # One list in shell and Python: what names a repository, nothing
        # that configures git.
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        # One list in five places: the installer's own (cleared at its
        # top and again in git_state), the copies of it the shim and the
        # launcher carry (their one state_of: TJ-5632), and Python's.
        block = re.search(r'\nGIT_REPO_VARS="((?:[A-Z_ ]|\\\n)+)"\n', text).group(1)
        cleared = set(block.replace("\\\n", " ").split())
        self.assertEqual(cleared, set(vs._GIT_ELSEWHERE))
        self.assertEqual(text.count("unset $GIT_REPO_VARS"), 2)
        state = text[text.index("\ngit_state() {"):text.index("\n# mirror_sync:")]
        self.assertIn("unset $GIT_REPO_VARS", state)
        self.assertEqual(text.count("unset GIT_"), 2, "the shim's and the launcher's alone")
        launcher = text[text.index("<<'LAUNCH'\n"):text.index("\nLAUNCH\n")]
        for where in (SHIM, launcher):
            shim = re.findall(r"\n +unset (GIT_DIR(?:[A-Z_ ]|\\\n)+)\n", where)
            self.assertEqual(len(shim), 1)
            self.assertEqual(set(shim[0].replace("\\\n", " ").split()), cleared)
        self.assertFalse({n for n in cleared if "CONFIG" in n})

    def test_a_python_that_does_not_start_isolated_is_not_called_old(self):
        """An interpreter that needs PYTHONHOME to start failed the
        isolated floor check and was called "not Python 3.12 or newer"."""
        r = self.installer("--add", "v0.2.0", STUB_NO_ISOLATED="1",
                           TAXJSON_PYTHON=str(self.stub / "python3.12"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("is Python 3.12.0, and does not start isolated "
                      "(`python -I`", r.stderr)
        self.assertNotIn("is not Python 3.12 or newer", r.stderr)
        r = self.installer("--add", "v0.2.0", STUB_NO_ISOLATED="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{self.stub}/python3.13 is Python 3.12.0, and does "
                      f"not start isolated", r.stderr)
        self.assertIn("TAXJSON_PYTHON=/path/to/python3.NN", r.stderr)
        self.assertFalse((self.versions / "v0.2.0").exists())
        # One that is too old is still said to be that.
        old = self.d / "oldpy"
        old.mkdir()
        (old / "python3").write_text(
            '#!/bin/sh\n[ "${1:-}" != -I ] || shift\n'
            'case "$1" in -c) exit 1 ;; --version) echo "Python 3.11.9" ;; '
            "esac\n")
        (old / "python3").chmod(0o755)
        r = self.installer("--add", "v0.2.0",
                           TAXJSON_PYTHON=str(old / "python3"))
        self.assertIn("is not Python 3.12 or newer", r.stderr)

    def test_a_launcher_a_newer_installer_wrote_is_left(self):
        """The launchers had no stamp: an older copy that
        got to run `default` wrote its older launcher over a newer one."""
        self.install("v0.2.0", "v0.3.0")
        self.assertEqual(self.default("v0.2.0").returncode, 0)
        tjs = self.launchers / "tjs"
        text = tjs.read_text()
        # (the installer's number: LAUNCH_API)
        api = re.search(r"^LAUNCH_API=(\d+)$", (REPO / "install.sh").read_text(
            encoding="utf-8"), re.M).group(1)
        self.assertIn(f"\n# launcher-api: {api}\n", text)
        newer = text.replace(f"# launcher-api: {api}\n", "# launcher-api: 7\n"
                             "# what a later installer added\n")
        tjs.write_text(newer)
        for run in (lambda: self.default("v0.3.0"),
                    lambda: self.installer("--default", "v0.2.0")):
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"{tjs} was written by a newer installer "
                          f"(launcher-api 7; this one writes {api}): left as it "
                          f"is", r.stdout)
            self.assertEqual(tjs.read_text(), newer)
            self.assertEqual((self.launchers / "taxjson").read_text(), text)
        self.assertEqual(self.launch("sum").stdout, "copy v0.2.0: sum\n")
        # A lower number, none, or the same number with another text (an
        # edit) is written again.
        for old in (text.replace(f"# launcher-api: {api}\n", "# launcher-api: 0\n"),
                    text.replace(f"# launcher-api: {api}\n", ""),
                    text + "# edited\n"):
            tjs.write_text(old)
            self.assertEqual(self.default("v0.3.0").returncode, 0)
            self.assertEqual(tjs.read_text(), text)
            self.assertEqual(self.default("v0.2.0").returncode, 0)


    def broken_with(self, copy, **files):
        """`copy` broken (its venv gone), holding files of the user's."""
        import shutil
        shutil.rmtree(copy / "venv")
        for name, text in files.items():
            (copy / name.replace("_", ".")).write_text(text)

    def killed_rebuild(self, tag, hold_git=False):
        """`install.sh --add TAG` of a broken copy, stopped with SIGKILL
        (by its process id) while pip runs, or, `hold_git`, at the look
        at the old folder (`git status --porcelain`), after the new copy
        was marked."""
        hold = self.d / "held"
        hold.write_text("")
        at = self.d / "held.at"
        env = self.env(STUB_PIP_HOLD="" if hold_git else str(hold))
        if hold_git:
            # A git that waits, once, at exactly `status --porcelain`.
            wrap = self.d / "gitwrap"
            wrap.mkdir(exist_ok=True)
            (wrap / "git").write_text(
                "#!/bin/bash\n"
                'if [ "${*: -2}" = "status --porcelain" ] && [ -e "' + str(hold)
                + '" ]; then\n  : > "' + str(at) + '"\n  while [ -e "'
                + str(hold) + '" ]; do /bin/sleep 0.1; done\nfi\n'
                'exec /usr/bin/git "$' '@"\n')
            (wrap / "git").chmod(0o755)
            env["PATH"] = f"{wrap}:{env['PATH']}"
        size = self.piplog.stat().st_size
        run = subprocess.Popen(
            ["bash", str(REPO / "install.sh"), "--add", tag], env=env,
            cwd=self.d, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(2400):
                if run.poll() is not None or at.exists() or (
                        not hold_git and self.piplog.stat().st_size > size):
                    break
                time.sleep(0.05)
            self.assertIsNone(run.poll(), "the installer is held")
            run.kill()                      # SIGKILL, its own process id
        finally:
            hold.unlink()                   # (the held child then ends)
            run.communicate(timeout=60)
        at.unlink(missing_ok=True)

    def asides(self):
        return sorted(p.name for p in self.versions.iterdir()
                      if p.name.startswith((".rebuild", ".kept")))

    def test_a_kept_folder_is_never_taken_for_a_stopped_rebuild(self):
        """A folder a rebuild kept on purpose (the user's files) had the
        name of one a killed rebuild left: after an uninstall the next
        install said "a rebuild was stopped half way", moved it back and
        renamed it: the path the user had been told was gone."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.broken_with(b, note_txt="mine\n", f_txt="changed by hand\n")
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kept = self.versions / ".kept-v0.3.0.1"
        self.assertIn(f"It is kept as {kept}: yours to look at and remove",
                      r.stdout)
        self.assertIn("?? note.txt", r.stdout)
        self.assertIn(" M f.txt", r.stdout)
        self.assertEqual(self.asides(), [".kept-v0.3.0.1"])
        # `tjs versions` names it, text and JSON; it is no copy.
        st = self.listed()
        self.assertEqual(st["aside"], [{"dir": str(kept), "version": "v0.3.0",
                                        "kind": "kept"}])
        self.assertIn(f"{kept} is a folder kept from a copy of v0.3.0 that "
                      f"was built again", " ".join(st["problems"]))
        self.assertIn(f"! {kept} is a folder kept", self.run_tjs(
            "versions").stdout)
        self.assertEqual([v["version"] for v in st["versions"]],
                         ["v0.3.0", "v0.2.0"])
        r = self.run_tjs("use", "--emit", ".kept-v0.3.0.1")
        self.assertEqual(r.returncode, 2)
        # Uninstall leaves it, said; the next install says nothing false
        # and does not touch it.
        r = self.run_tjs("uninstall", "v0.3.0", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"{kept} is a folder kept", r.stdout)
        self.assertIn("(not removed)", r.stdout)
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("stopped half way", r.stdout)
        self.assertNotIn("broken", r.stdout)
        # (every run says the folder is there, in one line)
        self.assertIn(f"NOTE: {kept} is a folder kept from a copy that was "
                      f"built again", r.stdout)
        self.assertEqual((kept / "note.txt").read_text(), "mine\n")
        self.assertEqual((kept / "f.txt").read_text(), "changed by hand\n")
        # Broken again with another file: a second folder, the next free
        # name; the first is as it was.
        self.broken_with(b, more_txt="more\n")
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"It is kept as {self.versions}/.kept-v0.3.0.2", r.stdout)
        self.assertEqual(self.asides(), [".kept-v0.3.0.1", ".kept-v0.3.0.2"])
        self.assertEqual((kept / "note.txt").read_text(), "mine\n")
        self.assertFalse((kept / "more.txt").exists())
        self.assertEqual((self.versions / ".kept-v0.3.0.2" / "more.txt"
                          ).read_text(), "more\n")

    def test_a_rebuild_killed_while_building_beside_a_kept_folder(self):
        """A kept folder was there when a second rebuild was killed during
        the build: the next install put the OLDER kept folder back as
        "the copy it had moved aside", and the folder the killed run had
        really moved was never named."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.broken_with(b, note_txt="old note\n")
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kept = self.versions / ".kept-v0.3.0.1"
        self.broken_with(b, new_txt="new note\n")
        self.killed_rebuild("v0.3.0")
        # As the kill left it: the copy aside under the in-progress
        # name, a half-made folder in its place, the kept one untouched.
        self.assertEqual(self.asides(), [".kept-v0.3.0.1", ".rebuild-v0.3.0"])
        st = self.listed()
        self.assertEqual({a["kind"] for a in st["aside"]}, {"kept", "rebuild"})
        self.assertIn(f"{self.versions}/.rebuild-v0.3.0 is what a rebuild of "
                      f"v0.3.0 that was stopped moved aside: tjs install "
                      f"v0.3.0 deals with it", " ".join(st["problems"]))
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("a rebuild of v0.3.0 was stopped half way: the copy it "
                      "had moved aside is back", r.stdout)
        # Every file of the user's is at a path the output named.
        second = self.versions / ".kept-v0.3.0.2"
        self.assertIn(f"It is kept as {second}", r.stdout)
        self.assertIn(f"NOTE: {kept} is a folder kept", r.stdout)
        self.assertEqual((second / "new.txt").read_text(), "new note\n")
        self.assertEqual((kept / "note.txt").read_text(), "old note\n")
        self.assertFalse((kept / "new.txt").exists())
        self.assertEqual(self.asides(), [".kept-v0.3.0.1", ".kept-v0.3.0.2"])
        self.assertEqual(vs.copy_state(b, "v0.3.0"), ("installed", ""))
        self.assertEqual(self.listed()["versions"][0]["checkout"], "at-tag")

    def test_a_rebuild_killed_after_the_copy_was_marked(self):
        """Killed after the new marker and before the old folder was
        looked at: the next run said "already installed" and the folder
        with the user's file stayed under the in-progress name, never
        named."""
        a, b = self.install("v0.2.0", "v0.3.0")
        self.broken_with(b, note_txt="mine\n")
        self.killed_rebuild("v0.3.0", hold_git=True)
        self.assertEqual(self.asides(), [".rebuild-v0.3.0"])
        self.assertEqual((b / ch.PINNED_MARKER).read_text(), "v0.3.0\n")
        self.assertIn("is what a rebuild of v0.3.0 that was stopped moved "
                      "aside", " ".join(self.listed()["problems"]))
        r = self.run_tjs("install", "v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("a rebuild of v0.3.0 was stopped after it had built "
                      "the copy and before it looked at the old folder",
                      r.stdout)
        kept = self.versions / ".kept-v0.3.0.1"
        self.assertIn(f"It is kept as {kept}", r.stdout)
        self.assertIn("already installed", r.stdout)
        self.assertEqual((kept / "note.txt").read_text(), "mine\n")
        self.assertEqual(self.asides(), [".kept-v0.3.0.1"])
        self.assertFalse((b / "note.txt").exists())
        # The same kill with nothing of the user's in the old folder:
        # the next run removes it, and nothing is left.
        self.broken_with(a)
        self.killed_rebuild("v0.2.0", hold_git=True)
        self.assertIn(".rebuild-v0.2.0", self.asides())
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.asides(), [".kept-v0.3.0.1"])
        # An in-progress folder in the way of a new rebuild is never
        # moved into: refused, both left.
        self.broken_with(a)
        stray = self.versions / ".rebuild-v0.2.0"
        stray.mkdir()
        (stray / "x.txt").write_text("x\n")
        r = self.run_tjs("install", "v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("is in the way", r.stderr)
        self.assertEqual(sorted(p.name for p in stray.iterdir()), ["x.txt"])
        self.assertEqual(vs.copy_state(a, "v0.2.0")[0], "broken")

    def test_the_managers_marker_a_link_is_no_manager_for_anyone(self):
        """The shim and the launcher read the manager copy's marker
        through a link; Python and the installer called that manager
        gone: two programs acted as the manager."""
        plain, c6, c7 = self.pinned()
        marker = c7 / ch.PINNED_MARKER
        (self.d / "marker7").write_text(marker.read_text())
        marker.unlink()
        marker.symlink_to(self.d / "marker7")
        before = sorted(p.name for p in self.versions.iterdir()
                        if p.name.startswith("v"))
        e = self.env()
        self.assertEqual(vs.manager(e)["state"], "missing")
        # A copy's shim: the manager is gone; nothing is handed to
        # v0.7.0, and the message names a program that works.
        for argv in (("versions", "--json"), ("uninstall", "v0.3.0", "--yes")):
            r = subprocess.run([str(c6 / "bin" / "tjs"), *argv],
                               capture_output=True, text=True, env=e,
                               cwd=self.d)
            self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
            self.assertIn("is run by the manager tjs, and it is gone",
                          r.stderr)
            self.assertIn(f"Type the command to {c6}/venv/bin/tjs", r.stderr)
        self.assertEqual(sorted(p.name for p in self.versions.iterdir()
                                if p.name.startswith("v")), before)
        # The launcher: the default (the same copy) is no copy either.
        r = self.launch("versions")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn(f"{c6}/venv/bin/tjs versions", r.stderr)
        # TAXJSON_VERSION naming it: not run.
        r = subprocess.run([str(c6 / "bin" / "tjs"), "sum"],
                           capture_output=True, text=True, cwd=self.d,
                           env=dict(e, TAXJSON_VERSION="v0.7.0"))
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        # The line the shim named works, and records one manager for all.
        r = subprocess.run([str(c6 / "venv" / "bin" / "tjs"), "install",
                            "v0.6.0"], capture_output=True, text=True, env=e,
                           cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.6.0\n")
        r = subprocess.run([str(c6 / "bin" / "tjs"), "versions", "--json"],
                           capture_output=True, text=True, env=e, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["manager"]["version"], "v0.6.0")


if __name__ == "__main__":
    unittest.main()
