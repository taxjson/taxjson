"""How a copy was built is the copy's own, kept and carried forward; and
what a development checkout may do to the machine's installs.

The extras, the fetch plugin and the Python are fixed when a copy is
built and recorded in it. An upgrade builds the next copy as the
default was built, unless told otherwise; options given for a release
that is installed are never silently dropped; `tjs install vX.Y.Z
--rebuild` builds an installed copy again in place. A development
checkout's `tjs upgrade` says what it is, builds and switches, and
never removes an older install's folder. `tjs channels` works on a
machine the installer made. Local made-up repositories and python
stand-ins only.
"""
import json
import os
import shutil
import subprocess

from _support.release_upgrades import _Upgrades
from taxjson.lib import versions as vs


class _WithFetch(_Upgrades):
    """Releases v0.4.0 to v0.6.0 carry the separate fetch plugin."""

    def setUp(self):
        super().setUp()
        pkg = self.dev / "packages" / "taxjson-fetch"
        pkg.mkdir(parents=True)
        (pkg / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        for tag in ("v0.4.0", "v0.5.0", "v0.6.0"):
            self.release(tag)

    def built(self, tag):
        text = (self.versions / tag / vs.BUILT_FILE).read_text()
        return dict(line.split("=", 1) for line in text.splitlines())

    def pip(self):
        lines = self.piplog.read_text().splitlines()
        self.piplog.write_text("")
        return lines


class TestBuildOptions(_WithFetch):

    def test_a_copy_records_how_it_was_built_and_versions_shows_it(self):
        self.upgrade("--version", "v0.4.0", ok=True)
        self.assertEqual(
            {k: v for k, v in self.built("v0.4.0").items() if k != "python"},
            {"extras": "fx", "fetch": "1", "python_version": "Python 3.12.0",
             "python_chosen": "", "python_wish": ""})
        self.assertTrue(os.path.isabs(self.built("v0.4.0")["python"]))
        self.installer("--add", "v0.5.0", TAXJSON_EXTRAS="fx,xlsx",
                       TAXJSON_WITH_FETCH="0")
        self.installer("--add", "v0.2.0")
        rows = {r["version"]: r["built"] for r in self.listed()["versions"]}
        self.assertEqual(rows["v0.4.0"]["extras"], ["fx"])
        self.assertIs(rows["v0.4.0"]["fetch"], True)
        self.assertEqual(rows["v0.5.0"]["extras"], ["fx", "xlsx"])
        self.assertIs(rows["v0.5.0"]["fetch"], False)
        # (a release from before the plugin was split off: no such choice)
        self.assertIsNone(rows["v0.2.0"]["fetch"])
        # The page names it only where a copy differs from the default.
        page = self.run_tjs("versions").stdout
        line = {x.split()[0]: x for x in page.splitlines() if x.startswith("  v")}
        self.assertIn("built: extras fx,xlsx; no fetch plugin", line["v0.5.0"])
        self.assertNotIn("built:", line["v0.4.0"])
        # (worded both ways: a copy that has the plugin where the default
        # has none)
        self.installer("--default", "v0.5.0")
        page = self.run_tjs("versions").stdout
        line = {x.split()[0]: x for x in page.splitlines() if x.startswith("  v")}
        self.assertIn("built: extras fx; fetch plugin in", line["v0.4.0"])
        # A copy built before this was recorded: null, and nothing said.
        (self.versions / "v0.2.0" / vs.BUILT_FILE).unlink()
        rows = {r["version"]: r["built"] for r in self.listed()["versions"]}
        self.assertIsNone(rows["v0.2.0"])

    def test_an_upgrade_builds_the_next_copy_as_the_default_was_built(self):
        other = self.d / "otherpy"
        other.mkdir()
        shutil.copy(self.stub / "python3", other / "python3.12")
        self.upgrade("--version", "v0.4.0", ok=True, TAXJSON_EXTRAS="fx,xlsx",
                     TAXJSON_WITH_FETCH="0",
                     TAXJSON_PYTHON=str(other / "python3.12"))
        self.config.joinpath("fetch").unlink()     # (only the copy says it)
        self.pip()
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertIn("options of the copies built now, as v0.4.0 was built: "
                      "extras fx,xlsx; taxjson-fetch left out; Python "
                      f"{other / 'python3.12'}", r.stdout)
        self.assertEqual(self.built("v0.5.0"), dict(
            self.built("v0.4.0"), python_wish=str(other / "python3.12")))
        log = self.pip()
        self.assertTrue(any("[fx,xlsx]" in c for c in log), log)
        self.assertFalse(any("packages/taxjson-fetch" in c for c in log), log)
        # Given now, the caller's options win, and are the next default's.
        r = self.upgrade("--version", "v0.6.0", "--with-fetch", ok=True,
                         TAXJSON_EXTRAS="")
        self.assertEqual((self.built("v0.6.0")["extras"],
                          self.built("v0.6.0")["fetch"]), ("", "1"))
        # The plain defaults are not announced.
        self.tearDown()
        self.setUp()
        self.upgrade("--version", "v0.4.0", ok=True)
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertNotIn("options of the copies built now", r.stdout)

    def test_options_for_a_release_that_is_installed_are_never_dropped_unsaid(
            self):
        self.upgrade("--version", "v0.4.0", ok=True)
        self.pip()
        for run, env in (
                (lambda **e: self.upgrade("--version", "v0.4.0", **e),
                 {"TAXJSON_EXTRAS": "fx,xlsx"}),
                (lambda **e: self.installer("--add", "v0.4.0", **e),
                 {"TAXJSON_WITH_FETCH": "0"}),
                (lambda **e: self.run_tjs("install", "v0.4.0", **e),
                 {"TAXJSON_EXTRAS": ""})):
            with self.subTest(env=env):
                r = run(**env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("NOTE: v0.4.0 is installed and keeps what it "
                              "was built with:\n         extras fx; "
                              "taxjson-fetch in; Python ", r.stdout)
                self.assertIn("tjs install v0.4.0 --rebuild", r.stdout)
                self.assertEqual(self.pip(), [])
                self.assertEqual(self.built("v0.4.0")["extras"], "fx")
        # The same options as it was built with: nothing to say.
        r = self.upgrade("--version", "v0.4.0", TAXJSON_EXTRAS="fx")
        self.assertNotIn("keeps what it was built with", r.stdout)

    def test_rebuild_builds_an_installed_copy_again_in_place(self):
        # The default and the manager at once (a release that has the
        # version commands), rebuilt by its own tjs: with other extras.
        self.real_release("v0.7.0")
        self.upgrade("--channel", "latest", ok=True)
        copy = self.versions / "v0.7.0"
        self.realify(copy)
        self.assertEqual(self.built("v0.7.0")["extras"], "fx")
        self.pip()
        r = self.launch("install", "v0.7.0", "--rebuild",
                        TAXJSON_EXTRAS="fx,xlsx", TAXJSON_OFFLINE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.7.0 is built again in place (--rebuild)", r.stdout)
        self.assertEqual(self.built("v0.7.0")["extras"], "fx,xlsx")
        # The closing block says what was done, and with what.
        self.assertIn("✅ taxjson v0.7.0 built again in place:", r.stdout)
        self.assertIn("   with: extras fx,xlsx; taxjson-fetch in; Python ",
                      r.stdout)
        self.assertNotIn("installed side by side", r.stdout)
        self.assertTrue(any("[fx,xlsx]" in c for c in self.pip()))
        self.assertEqual(self.default_is(), "v0.7.0")
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.7.0\n")
        self.assertEqual([p.name for p in self.versions.iterdir()
                          if p.name.startswith((".rebuild", ".kept"))], [])
        # With nothing given it is built as it was.
        r = self.installer("--add", "v0.7.0", "--rebuild")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.built("v0.7.0")["extras"], "fx,xlsx")
        # A build that fails puts the copy back as it was.
        r = self.installer("--add", "v0.7.0", "--rebuild", STUB_SAYS="9.9.9",
                           TAXJSON_EXTRAS="")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.built("v0.7.0")["extras"], "fx,xlsx")
        self.assertEqual(self.runs("tjs", "x"), "copy v0.7.0: x")
        # (the copy was not broken, and the line named is the one that
        # does it again)
        self.assertIn("the copy is back as it was", r.stderr)
        self.assertIn("tjs install v0.7.0 --rebuild", r.stderr)
        self.assertNotIn("broken", r.stdout + r.stderr)
        # A rebuild never silently does nothing: with only bin/ gone it
        # still builds; with a ps that cannot name a lock's holder it
        # refuses, with the reason.
        shutil.rmtree(self.versions / "v0.7.0" / "bin")
        self.pip()
        r = self.installer("--add", "v0.7.0", "--rebuild", TAXJSON_EXTRAS="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.built("v0.7.0")["extras"], "")
        self.assertTrue(self.pip())
        fake = self.d / "fakeps"
        fake.mkdir()
        (fake / "ps").write_text("#!/bin/sh\nexit 1\n")
        (fake / "ps").chmod(0o755)
        r = self.installer("--add", "v0.7.0", "--rebuild",
                           PATH=f"{fake}:{self.env()['PATH']}")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("need a ps with `-o lstart=`", r.stderr)
        self.assertNotIn("already installed", r.stdout)

    def test_a_new_copy_beside_is_built_as_the_default_was(self):
        self.upgrade("--version", "v0.4.0", ok=True, TAXJSON_EXTRAS="fx,xlsx")
        self.pip()
        # `tjs install` of another release: one rule for every new copy.
        r = self.installer("--add", "v0.5.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("options of the copies built now, as v0.4.0 was built: "
                      "extras fx,xlsx", r.stdout)
        self.assertEqual(self.built("v0.5.0")["extras"], "fx,xlsx")
        # Built otherwise on purpose, then made the default: said.
        self.installer("--add", "v0.6.0", TAXJSON_EXTRAS="fx",
                       TAXJSON_WITH_FETCH="0")
        r = self.installer("--default", "v0.6.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("! v0.6.0 was built otherwise than v0.4.0: extras fx; "
                      "taxjson-fetch left out", r.stdout)
        self.assertIn("tjs install v0.6.0 --rebuild", r.stdout)
        # The same options: nothing said.
        r = self.installer("--default", "v0.5.0")
        self.assertIn("! v0.5.0 was built otherwise than v0.6.0", r.stdout)
        r = self.installer("--default", "v0.4.0")
        self.assertNotIn("was built otherwise", r.stdout)

    def test_a_default_with_no_record_or_a_damaged_one_is_said(self):
        self.upgrade("--version", "v0.4.0", ok=True, TAXJSON_EXTRAS="fx,xlsx")
        record = self.versions / "v0.4.0" / vs.BUILT_FILE
        text = record.read_text()
        record.unlink()
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertIn("NOTE: how v0.4.0 was built is not recorded:\n         "
                      "the copies built now get the plain options (extras "
                      "fx).", r.stdout)
        self.assertEqual(self.built("v0.5.0")["extras"], "fx")
        # Damaged (a hand edit): said as that, never as a variable
        # nobody set; nothing of it is run.
        self.installer("--default", "v0.4.0")
        record.write_text(text.replace("extras=fx,xlsx",
                                       "extras=fx;touch X,$(touch Y)"))
        r = self.upgrade("--version", "v0.6.0", ok=True)
        self.assertIn("NOTE: the record of how v0.4.0 was built is damaged",
                      r.stdout)
        self.assertNotIn("TAXJSON_EXTRAS", r.stdout + r.stderr)
        self.assertEqual(self.built("v0.6.0")["extras"], "fx")
        self.assertFalse((self.d / "X").exists() or (self.d / "Y").exists())

    def test_a_named_python_that_is_gone_is_said_and_the_wish_kept(self):
        other = self.d / "otherpy"
        other.mkdir()
        shutil.copy(self.stub / "python3", other / "python3.12")
        self.upgrade("--version", "v0.4.0", ok=True,
                     TAXJSON_PYTHON=str(other / "python3.12"))
        shutil.rmtree(other)
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertIn("its Python cannot be used now\n   (gone, or no Python 3.12 or "
                      "newer): the first one found is used, the wish is "
                      f"kept:\n     {other / 'python3.12'}", r.stdout)
        built = self.built("v0.5.0")
        self.assertEqual((built["python_chosen"], built["python_wish"]),
                         ("1", str(other / "python3.12")))
        self.assertNotEqual(built["python"], str(other / "python3.12"))

    def test_the_fetch_line_at_the_end_says_why(self):
        self.installer("--add", "v0.4.0", TAXJSON_WITH_FETCH="0")
        self.installer("--default", "v0.4.0")
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertIn("left out of the copies built (as the default was "
                      "built)", r.stdout)
        self.assertNotIn("remembered", r.stdout)
        r = self.upgrade("--version", "v0.6.0", "--without-fetch", ok=True)
        self.assertIn("(--without-fetch, remembered)", r.stdout)

    def test_a_dry_run_checks_the_extras_as_the_build_does(self):
        # (a release with dependency locks)
        req = self.dev / "requirements"
        req.mkdir()
        for name in ("build", "core", "fx"):
            (req / f"{name}.txt").write_text("")
        self.release("v0.7.0")
        for env in ({"TAXJSON_DRY_RUN": "1"}, {}):
            r = self.upgrade("--version", "v0.7.0", TAXJSON_EXTRAS="nosuch",
                             **env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("no extra [nosuch]", r.stderr)

    def test_a_copy_that_was_finished_never_keeps_the_building_mark(self):
        self.upgrade("--version", "v0.4.0", ok=True)
        from taxjson.lib import channels as ch
        mark = self.versions / "v0.4.0" / ch.BUILDING_MARKER
        mark.write_text("v0.4.0\n")       # (a run killed past the marker)
        self.upgrade("--version", "v0.4.0", ok=True)
        self.assertFalse(mark.exists())

    def test_a_rebuild_that_was_killed_keeps_the_options_for_the_next_copy(
            self):
        self.upgrade("--version", "v0.4.0", ok=True, TAXJSON_EXTRAS="fx,xlsx")
        # Killed while it built: the copy, with its record, is aside.
        (self.versions / "v0.4.0").rename(self.versions / ".rebuild-v0.4.0")
        r = self.upgrade("--version", "v0.5.0", ok=True)
        self.assertIn("as v0.4.0 was built: extras fx,xlsx", r.stdout)
        self.assertEqual(self.built("v0.5.0")["extras"], "fx,xlsx")
        # ... and `tjs install` of that release puts the copy back.
        r = self.installer("--add", "v0.4.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.built("v0.4.0")["extras"], "fx,xlsx")

    def test_the_launcher_tells_a_rebuild_that_runs_from_one_that_was_stopped(
            self):
        self.upgrade("--version", "v0.4.0", ok=True)
        # While it is rebuilt the copy's folder is aside and its lock
        # names a builder that lives (here: this test's own process).
        (self.versions / "v0.4.0").rename(self.versions / ".rebuild-v0.4.0")
        lock = self.versions / ".v0.4.0.lock"
        lock.mkdir()
        import subprocess as sp
        began = " ".join(sp.run(
            ["ps", "-o", "lstart=", "-p", str(os.getpid())], text=True,
            capture_output=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                                      "TZ": "UTC0"}).stdout.split())
        (lock / "pid").write_text(f"{os.getpid()} {began}\n")
        r = self.launch("run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("the default taxjson, v0.4.0, is being built again "
                      f"right now (process {os.getpid()})", r.stderr)
        self.assertIn("Wait for it to finish", r.stderr)
        # The builder is gone (killed), or its name cannot be read: never
        # "wait"; the line that mends it is named.
        dead = sp.Popen(["true"])
        dead.wait()
        # (a process that lives on that number and began at another
        # time is another process: the number was used again; 0 and a
        # negative number name no process)
        for text in (f"{dead.pid} Mon Jan  1 00:00:00 2026\n",
                     f"{os.getpid()} Mon Jan  1 00:00:00 2026\n",
                     "0 x\n", "-1 x\n", None):
            with self.subTest(pid=text):
                if text is None:
                    (lock / "pid").unlink()
                else:
                    (lock / "pid").write_text(text)
                r = self.launch("run")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("a rebuild of the default taxjson, v0.4.0, was "
                              "stopped before it finished", r.stderr)
                self.assertNotIn("Wait", r.stderr)
                self.assertIn("Install it again: bash -c", r.stderr)
        # With a manager's tjs on the machine, that one, by its path.
        self.fake_copy("v0.9.0", capable=True, manager="v0.9.0")
        r = self.launch("run")
        self.assertIn(f"Build this one again in place: {self.versions}/"
                      "v0.9.0/venv/bin/tjs install v0.4.0", r.stderr)
        for line in r.stderr.splitlines():
            self.assertLess(len(line) - 2 * len(str(self.versions)) + 70,
                            117, line)
        # Not for a release the repository, as last read, has no more.
        tags = self.versions / vs.MIRROR / "taxjson-remote-tags"
        was = tags.read_text()
        tags.write_text("".join(
            ln for ln in was.splitlines(True) if ln.strip() != "v0.4.0"))
        r = self.launch("run")
        self.assertIn("was stopped before it finished", r.stderr)
        self.assertIn("Make one the default:", r.stderr)
        self.assertNotIn("Build this one again", r.stderr)
        tags.write_text(was)
        # ... and the installer line does mend it: the copy is put back.
        r = self.installer("--add", "v0.4.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.runs("tjs", "x")[:11], "copy v0.4.0")

    def test_a_python_named_by_a_bare_name_is_carried_as_typed(self):
        named = self.d / "namedpy"
        named.mkdir()
        shutil.copy(self.stub / "python3", named / "python3.11x")
        path = f"{self.env()['PATH']}:{named}"
        self.upgrade("--version", "v0.4.0", ok=True, PATH=path,
                     TAXJSON_PYTHON="python3.11x")
        self.assertEqual(self.built("v0.4.0")["python_wish"], "python3.11x")
        # The next copy is built with it, found on PATH again.
        r = self.upgrade("--version", "v0.5.0", ok=True, PATH=path)
        self.assertIn("as v0.4.0 was built: Python python3.11x", r.stdout)
        built = self.built("v0.5.0")
        self.assertEqual((built["python"], built["python_wish"],
                          built["python_chosen"]),
                         (str(named / "python3.11x"), "python3.11x", "1"))
        # Not on PATH any more: said, the wish kept.
        r = self.upgrade("--version", "v0.6.0", ok=True)
        self.assertIn("its Python cannot be used now\n   (gone, or no Python 3.12 or "
                      "newer): the first one found is used, the wish is "
                      "kept:\n     python3.11x", r.stdout)
        self.assertEqual(self.built("v0.6.0")["python_wish"], "python3.11x")

    def test_tjs_default_away_from_a_copy_with_no_record_says_so(self):
        self.upgrade("--version", "v0.4.0", ok=True)
        self.installer("--add", "v0.5.0")
        (self.versions / "v0.4.0" / vs.BUILT_FILE).unlink()
        r = self.installer("--default", "v0.5.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("! how v0.4.0 was built is not recorded; v0.5.0: "
                      "extras fx; taxjson-fetch in", r.stdout)

    def test_what_rebuild_refuses(self):
        self.upgrade(ok=True)
        for args, needle in ((("install", "--rebuild"), "which?"),
                             (("install", "v0.3.0", "--rebuild"),
                              "v0.3.0 is not installed"),
                             (("install", "stable", "--rebuild"), "which?")):
            with self.subTest(args=args):
                r = self.run_tjs(*args, TAXJSON_OFFLINE="0")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(needle, r.stderr)
        r = self.installer("--rebuild")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        r = self.installer("--add", "stable", "--rebuild")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_the_hints_name_the_rebuild(self):
        from taxjson.lib import install_hint
        self.assertIn("--rebuild", install_hint.extra_hint("xlsx"))
        self.assertNotIn("re-run the installer", install_hint.extra_hint("xlsx"))


class TestADevelopmentCheckout(_Upgrades):
    """`self.tjs` is this tree run from its checkout: a development
    checkout, whose installer is unreleased code."""

    FIRST = "This tjs is a development checkout, not a release: "

    def test_it_says_what_it_is_and_converts_as_any_run_does(self):
        old = self.old_layout("v0.2.0")
        r = self.run_tjs("upgrade", TAXJSON_OFFLINE="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # (said on stderr: stdout stays the command's own)
        first = r.stderr.splitlines()[:3]
        self.assertTrue(first[0].startswith(self.FIRST), first)
        self.assertIn("unreleased", first[1])
        self.assertEqual(first[2], f"  The releases come from: {self.origin}")
        # Built and switched; the folder is left, as by any run.
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.runs("tjs", "x"), "copy v0.2.0: x")
        self.assertTrue((old / "venv" / "bin" / "tjs").is_file())
        self.assertIn("The older install is left where it is, untouched",
                      r.stdout)
        # `tjs install` and `tjs default` say it too.
        r = self.run_tjs("install", "v0.3.0", TAXJSON_OFFLINE="0")
        self.assertTrue(r.stderr.startswith(self.FIRST), r.stderr[:200])
        r = self.run_tjs("default", "v0.3.0")
        self.assertTrue(r.stderr.startswith(self.FIRST), r.stderr[:200])
        self.assertEqual(self.default_is(), "v0.3.0")
        # The signal is the command's own: a variable of that name in
        # the shell changes nothing for the installer.
        r = self.upgrade(TAXJSON_FROM_DEV="0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("development checkout", r.stdout + r.stderr)

    def test_an_older_install_elsewhere_is_no_development_checkout(self):
        # Its tjs (this tree's code, at a release tag, on no branch, with
        # a venv) typed with no TAXJSON_DIR in the shell.
        self.real_release("v0.5.0")
        there = self.old_layout("v0.5.0", where=self.d / "elsewhere",
                                links=False)
        self.realify_old(there)
        r = subprocess.run([str(there / "venv" / "bin" / "tjs"), "upgrade",
                            "--dry-run"], capture_output=True, text=True,
                           env=self.env(TAXJSON_OFFLINE="0"), cwd=self.d,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("development checkout", r.stderr)

    def realify_old(self, old):
        import sys
        for name in ("tjs", "taxjson"):
            exe = old / "venv" / "bin" / name
            exe.write_text(
                "#!/bin/sh\n"
                f"exec {sys.executable} -P -c \"import sys; "
                f"sys.path.insert(0, '{old}/src'); sys.argv[0] = '{exe}'; "
                "from taxjson.cli.main import main; main()\" \"$" "@\"\n")

    def test_with_no_origin_the_refusal_names_the_command_typed(self):
        from unittest import mock
        with mock.patch.object(vs, "_git_here", return_value=None):
            for what, run in (
                    ("tjs upgrade", lambda: vs.upgrade_plan(
                        None, env=self.env(TAXJSON_REPO="",
                                           TAXJSON_OFFLINE="0"))),):
                with self.assertRaises(vs.VersionsError) as e:
                    run()
                self.assertIn(f"TAXJSON_REPO=URL {what}",
                              " ".join(e.exception.details))


class TestChannelsOnAnInstalledMachine(_Upgrades):
    """`tjs channels` with no development checkout reads the versions
    folder's mirror: on a new install, on a converted one."""

    def channels(self, *args, **env):
        e = {"TAXJSON_DEV_DIR": "", "TAXJSON_OFFLINE": "0"}
        e.update(env)
        return self.launch("channels", *args, **e)

    def on_a_copy_that_has_the_commands(self, convert=False):
        self.real_release("v0.5.0")
        if convert:
            self.old_layout("v0.2.0", channel="latest")
        self.upgrade("--channel", "latest", ok=True)
        self.realify(self.versions / "v0.5.0")

    def test_a_new_install(self):
        self.on_a_copy_that_has_the_commands()
        r = self.channels("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual(st["source_kind"], "releases mirror")
        self.assertTrue(st["online"])
        self.assertEqual(st["channels"], {"stable": "v0.2.0",
                                          "beta": "v0.3.0",
                                          "latest": "v0.5.0"})
        box = st["this_box"]
        self.assertEqual(set(box), {"dir", "installed", "release", "commit",
                                    "branch", "channel"})
        self.assertEqual((box["installed"], box["release"], box["channel"],
                          box["dir"]),
                         (True, "v0.5.0", "latest",
                          str(self.versions / "v0.5.0")))
        self.assertEqual(st["releases"][0]["marks"], ["latest", "this-box"])
        # A release tagged since is read now (a fresh reading).
        self.release("v0.6.0")
        r = self.channels("all", "--json")
        self.assertEqual(json.loads(r.stdout)["channels"]["latest"], "v0.6.0")
        self.assertEqual(json.loads(r.stdout)["total"], 5)
        # The page, and offline: the last reading, with its day, said.
        r = self.channels()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("latest:    v0.6.0", r.stdout)
        self.assertIn("this box:  v0.5.0", r.stdout)
        for how in ({"TAXJSON_OFFLINE": "1"}, {}):
            args = () if how else ("--offline",)
            r = self.channels(*args, **how)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("the releases as read 20", r.stdout)
            self.assertIn("latest:    v0.6.0", r.stdout)
        # A remote that cannot be read is "offline" too, never an error.
        self.origin.rename(self.d / "away.git")
        try:
            r = self.channels("--json")
        finally:
            (self.d / "away.git").rename(self.origin)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(json.loads(r.stdout)["online"])

    def test_a_converted_install(self):
        self.on_a_copy_that_has_the_commands(convert=True)
        self.assertTrue(self.old.is_dir())
        st = json.loads(self.channels("--json").stdout)
        self.assertEqual(st["source_kind"], "releases mirror")
        self.assertEqual(st["this_box"]["release"], "v0.5.0")

    def test_from_a_development_checkout_it_reads_the_checkout(self):
        self.upgrade(ok=True)
        r = self.run_tjs("channels", "--json", "--offline",
                         TAXJSON_DEV_DIR=str(self.dev))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual(st["source_kind"], "development checkout")
        self.assertEqual(st["this_box"]["release"], "v0.2.0")

    def test_with_no_mirror_it_makes_it_or_names_a_line_that_works(self):
        self.on_a_copy_that_has_the_commands()
        shutil.rmtree(self.versions / ".repo")
        # Online: read now, the mirror made again.
        r = self.channels("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads(r.stdout)["online"])
        self.assertTrue((self.versions / ".repo").is_dir())
        # Not reachable: an error that names what does read them.
        shutil.rmtree(self.versions / ".repo")
        self.origin.rename(self.d / "away.git")
        try:
            r = self.channels()
        finally:
            (self.d / "away.git").rename(self.origin)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("the releases have not been read on this machine yet",
                      r.stderr)
        self.assertIn("`tjs upgrade` reads them", r.stderr)
        self.assertNotIn("--dry-run", r.stderr)

    def test_a_reading_that_is_refused_is_said_as_what_it_is(self):
        self.on_a_copy_that_has_the_commands()
        # A release tag moved: not "offline", and no cross left in.
        self.git(self.dev, "tag", "-f", "-a", "v0.3.0", "-m", "again", "HEAD")
        self.git(self.dev, "push", "-q", "-f", "origin", "v0.3.0")
        r = self.channels()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = [x for x in r.stdout.splitlines() if "NOT read now" in x]
        self.assertEqual(said, [
            "(the releases were NOT read now — showing the last reading: a "
            "release tag of the repository moved (`tjs upgrade --dry-run` "
            "says it in full); the releases as read "
            + said[0].rsplit(" ", 1)[1]] if said else ["?"])
        self.assertNotIn("offline", r.stdout)
        self.assertNotIn("✗", r.stdout)
        st = json.loads(self.channels("--json").stdout)
        self.assertFalse(st["online"])
        self.assertTrue(st["offline_reason"].startswith(
            "not read: a release tag of the repository moved"))
        # A damaged mirror is an error, never an empty page.
        (self.versions / ".repo" / "HEAD").unlink()
        r = self.channels("--offline")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("the releases mirror is damaged", r.stderr)
        self.assertNotIn("no channels.json yet", r.stdout)
