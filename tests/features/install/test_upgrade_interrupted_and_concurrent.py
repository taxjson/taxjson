"""An upgrade that is stopped, fails to write, or meets another one.

Whatever stops the installer (a kill, a write that cannot be made)
leaves a machine whose `tjs` still runs one whole install, the old one
or the new one, and the next run finishes the work. Two upgrades at
once: one builds, the other is refused or waits its turn. A run that
is going on when the default moves finishes on the copy it started
from. Every wait here is for a file another process writes or removes
(hold files), never for a time to pass. Local made-up repositories and
python stand-ins only.
"""
import os
import signal
import subprocess

from _support.release_channel_repos import REPO
from _support.release_upgrades import _Upgrades, snapshot
from taxjson.lib import versions as vs


class _Converting(_Upgrades):
    """The run every row here interrupts: a machine with an older
    install of v0.1.0 (the layout before the copies) is upgraded to the
    stable release, v0.2.0, which has no version commands, so v0.5.0
    (the newest release that has them) is built beside it. It writes
    every file an upgrade can write."""

    def setUp(self):
        super().setUp()
        self.real_release("v0.5.0")
        self.old_layout("v0.1.0")
        self.old_was = snapshot(self.old)

    def whole(self):
        """`tjs` and `taxjson` each run one whole install: which."""
        return [self.runs(n, "x") for n in ("tjs", "taxjson")]

    def no_litter(self):
        """No file written beside another and never renamed is left."""
        left = []
        for root, _dirs, files in os.walk(self.home):
            if os.sep + ".repo" in root or os.sep + "venv" in root:
                continue
            left += [os.path.join(root, f) for f in files
                     if ".new." in f or f.endswith(".tmp")
                     or f.startswith(".channel.")]
        self.assertEqual(left, [])

    def finished(self, r=None):
        """The state an uninterrupted run leaves."""
        if r is not None:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.whole(), ["copy v0.2.0: x", "copy v0.2.0: x"])
        for name in ("tjs", "taxjson"):
            self.assertIn(vs.LAUNCH_SIGN,
                          (self.launchers / name).read_text())
        self.assertEqual((self.versions / vs.MANAGER_PTR).read_text(),
                         "v0.5.0\n")
        self.assertEqual((self.versions / vs.LAUNCHERS_FILE).read_text(),
                         f"{self.launchers}\n")
        self.assertEqual((self.versions / vs.LAYOUT_FILE).read_text(),
                         f"{vs.MANAGER_API}\n")
        self.assertEqual(self.remembered(), "stable")
        # (the older install's folder is left, whole, by every run)
        self.assertEqual(snapshot(self.old), self.old_was)
        self.assertEqual(
            [p.name for p in self.versions.iterdir() if "lock" in p.name], [])
        self.no_litter()


OLD = "older install v0.1.0: x"
NEW = "copy v0.2.0: x"


class TestAWriteThatFails(_Converting):
    """A full disk, stood in for by the one rename (or removal) that
    fails: at each file the upgrade writes."""

    # (the place, what `tjs` and `taxjson` run after the failed run)
    ROWS = (
        ("mv:*/.repo/taxjson-remote-tags", [OLD, OLD]),
        ("mv:*/v0.2.0/.taxjson-pinned", [OLD, OLD]),
        ("mv:*/taxjson-versions/manager", [OLD, OLD]),
        ("mv:*/taxjson-versions/.layout", [OLD, OLD]),
        ("mv:*/taxjson-versions/default", [OLD, OLD]),
        ("mv:*/.local/bin/tjs", [OLD, OLD]),
        ("mv:*/.local/bin/taxjson", [NEW, OLD]),
        ("mv:*/taxjson-versions/.launchers", [NEW, NEW]),
        ("mv:*/.config/taxjson/channel", [NEW, NEW]),
    )

    def test_each_place_leaves_a_whole_install_and_the_next_run_finishes(self):
        for place, runs in self.ROWS:
            with self.subTest(place=place):
                self.tearDown()
                self.setUp()
                if place.endswith("/channel"):
                    self.chfile.unlink()    # (nothing remembered yet)
                r = self.upgrade(STUB_FAIL_AT=place)
                if place.endswith("/channel"):
                    # (the last write: the install is whole; it is said)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn("! the channel could not be remembered",
                                  r.stdout)
                else:
                    self.assertNotEqual(r.returncode, 0,
                                        r.stdout + r.stderr)
                self.assertIn("No space left on device", r.stderr)
                self.assertEqual(snapshot(self.old), self.old_was)
                self.assertEqual(self.whole(), runs)
                # No lock is left held, and nothing half-written.
                self.assertEqual([p.name for p in self.versions.iterdir()
                                  if "lock" in p.name], [])
                self.no_litter()
                if place.endswith("v0.2.0/.taxjson-pinned"):
                    self.assertFalse((self.versions / "v0.2.0").exists())
                    self.assertIn("nothing half-made is left", r.stderr)
                self.finished(self.upgrade())

    def test_a_failed_move_of_the_default_leaves_the_default(self):
        # An upgrade of a converted machine, v0.2.0 to v0.3.0: the
        # default's file cannot be written: v0.2.0 stays the default,
        # v0.3.0 is installed beside it, exit 1.
        self.finished(self.upgrade())
        self.set_channels("v0.3.0")
        r = self.upgrade(STUB_FAIL_AT="mv:*/taxjson-versions/default")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.whole(), [NEW, NEW])
        self.assertTrue((self.versions / "v0.3.0" / "bin" / "tjs").is_file())
        self.no_litter()
        self.upgrade(ok=True)
        self.assertEqual(self.default_is(), "v0.3.0")


class TestAKilledUpgrade(_Converting):
    """SIGKILL, to the installer's own process id, at each point of the
    conversion: nothing runs after it; the next run finishes."""

    def killed_in_the_build(self):
        self.hold.write_text("")
        p = subprocess.Popen(
            ["bash", str(REPO / "install.sh")],
            env=self.env(STUB_PIP_HOLD=str(self.hold)),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            stdin=subprocess.DEVNULL)
        try:
            # (the python stand-in notes its pip run, then waits)
            self.wait_until(self.piplog.read_text, p, "the build")
            os.kill(p.pid, signal.SIGKILL)
        finally:
            if p.poll() is None:
                p.kill()
            self.hold.unlink()
        out, _ = p.communicate(timeout=60)
        self.assertEqual(p.returncode, -signal.SIGKILL, out)
        return out

    def test_during_the_build(self):
        self.killed_in_the_build()
        # The older install is untouched and still what runs; the
        # half-made copy is no copy.
        self.assertEqual(self.whole(), [OLD, OLD])
        self.assertIsNone(self.default_is())
        self.assertTrue((self.launchers / "tjs").is_symlink())
        self.assertFalse((self.versions / "v0.2.0" / ".taxjson-pinned")
                         .exists())
        r = self.upgrade()
        self.assertIn("stopped without finishing — taking over its lock",
                      r.stdout)
        self.assertIn("holds a build of v0.2.0 that did not finish — "
                      "removed, building it again", r.stdout)
        self.finished(r)

    def test_after_the_defaults_file_before_the_launchers(self):
        self.killed_at("mv:*/.local/bin/tjs")
        # Nothing reads the default's file yet: the links still lead to
        # the older install, whole.
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.whole(), [OLD, OLD])
        self.assertTrue((self.launchers / "tjs").is_symlink())
        # `tjs versions` (a tjs that has the command) says what is so.
        st = self.listed()
        self.assertEqual(st["old_install"], str(self.old))
        self.assertTrue(any("is still the link of the older install" in p
                            and "tjs upgrade converts it" in p
                            for p in st["problems"]), st["problems"])
        self.finished(self.upgrade())

    def test_between_the_two_launchers(self):
        self.killed_at("mv:*/.local/bin/taxjson")
        # The one step that is not atomic: for as long as it is left,
        # `tjs` is the new default and `taxjson` the older install, each
        # whole.
        self.assertEqual(self.whole(), [NEW, OLD])
        self.assertTrue((self.launchers / "taxjson").is_symlink())
        self.finished(self.upgrade())

    def test_after_the_launchers_before_the_channel_is_remembered(self):
        self.chfile.unlink()                 # (nothing remembered yet)
        self.killed_at("mv:*/.config/taxjson/channel")
        self.assertEqual(self.whole(), [NEW, NEW])
        self.assertIsNone(self.remembered())
        self.assertEqual(snapshot(self.old), self.old_was)
        # The next run sweeps what was written beside and finishes.
        self.finished(self.upgrade())


class TestTwoAtOnce(_Upgrades):

    def held(self, *args, **env):
        self.hold.write_text("")
        return subprocess.Popen(
            ["bash", str(REPO / "install.sh"), *args], env=self.env(**env),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            stdin=subprocess.DEVNULL)

    def test_the_second_upgrade_is_refused_while_the_first_builds(self):
        p = self.held(STUB_PIP_HOLD=str(self.hold))
        try:
            self.wait_until(self.piplog.read_text, p, "the build")
            r = self.upgrade()
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(f"Another install of v0.2.0 is running (process "
                          f"{p.pid})", r.stderr)
            self.assertIn("nothing was done", r.stderr)
            self.assertIsNone(self.default_is())
        finally:
            self.hold.unlink()
            out, _ = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(self.default_is(), "v0.2.0")
        self.assertEqual(self.runs(), "taxjson 0.2.0")

    def test_a_channel_never_goes_back_behind_an_upgrade_made_meanwhile(self):
        self.upgrade("--version", "v0.1.0", ok=True)
        # The stable run (v0.2.0) is held in its build; the beta run
        # (v0.3.0) is made whole meanwhile.
        self.piplog.write_text("")      # (the build of THIS run is waited for)
        p = self.held(STUB_PIP_HOLD=str(self.hold))
        try:
            self.wait_until(self.piplog.read_text, p, "the build")
            r = self.upgrade("--channel", "beta")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.default_is(), "v0.3.0")
        finally:
            self.hold.unlink()
            out, _ = p.communicate(timeout=120)
        # The stable run finds the default ahead of it, under the lock:
        # left there, said; never "default: v0.2.0 (was v0.3.0 ...)".
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(self.default_is(), "v0.3.0")
        self.assertIn("the default is v0.3.0 now (moved while this run "
                      "worked), newer than v0.2.0: left there", out)
        self.assertIn("default v0.3.0 is newer than the stable release "
                      "(v0.2.0): nothing to upgrade", out)
        self.assertNotIn("default: v0.2.0", out)
        self.assertTrue((self.versions / "v0.2.0" / "bin" / "tjs").is_file())

    def test_a_run_that_stays_never_writes_the_default(self):
        # The default, v0.3.0, is newer than stable (v0.2.0): the run
        # stays. Held before its switch while a named downgrade is made
        # whole, it leaves the default where that put it.
        self.upgrade("--channel", "beta", ok=True)
        p = self.held("--channel", "stable",
                      STUB_HOLD_AT="rm:*/v0.3.0/.taxjson-building")
        try:
            self.wait_for(self.reached, p)
            self.upgrade("--version", "v0.1.0", ok=True)
            self.assertEqual(self.default_is(), "v0.1.0")
        finally:
            self.hold.unlink()
            out, _ = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out)
        self.assertIn("newer than stable (v0.2.0) — staying", out)
        self.assertIn("the default is v0.1.0 now (moved while this run "
                      "worked); this run was staying: left there", out)
        self.assertIn("default v0.1.0 was set while this run worked: left "
                      "as it is (this run changed nothing)", out)
        self.assertNotIn("default: v0.3.0", out)
        self.assertEqual(self.default_is(), "v0.1.0")
        self.assertEqual(self.runs(), "taxjson 0.1.0")

    def test_a_move_of_the_default_waits_its_turn_or_says_so(self):
        self.upgrade(ok=True)
        self.set_channels("v0.3.0")
        # The first is held with the versions folder's lock, at the
        # default's file.
        p = self.held(STUB_HOLD_AT="mv:*/taxjson-versions/default")
        try:
            self.wait_for(self.reached, p)
            # One that does not wait: refused, exit 2, nothing done.
            r = self.upgrade("--version", "v0.1.0", TAXJSON_STATE_WAIT="1")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("Another install or change of the default is "
                          f"running (process {p.pid}) — nothing was done",
                          r.stderr)
            self.assertFalse((self.versions / "v0.1.0").exists())
            # One that waits: it goes on when the first is done, and the
            # default is where the last one put it.
            q = subprocess.Popen(
                ["bash", str(REPO / "install.sh"), "--version", "v0.1.0"],
                env=self.env(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                stdin=subprocess.DEVNULL)
            line = q.stdout.readline()
            while "waiting for another install" not in line:
                self.assertTrue(line, "the second run ended early")
                line = q.stdout.readline()
        finally:
            self.hold.unlink()
        out, _ = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out)
        self.assertIn("default: v0.3.0  (was v0.2.0; channel stable)", out)
        out, _ = q.communicate(timeout=120)
        self.assertEqual(q.returncode, 0, out)
        self.assertIn("default: v0.1.0  (was v0.3.0; named", out)
        self.assertEqual(self.default_is(), "v0.1.0")

    def test_a_run_that_is_going_on_finishes_on_the_copy_it_started_from(self):
        self.upgrade(ok=True)
        copy = self.versions / "v0.2.0"
        started = self.d / "started"
        # The default's program, slowed: it says it started, waits for
        # the hold file to go, then reads a file of its own release.
        exe = copy / "venv" / "bin" / "tjs"
        exe.write_text(
            "#!/bin/sh\n"
            "here=\"$(cd \"$(dirname \"$0\")/../..\" && pwd)\"\n"
            f"echo started > '{started}'\n"
            f"while [ -e '{self.hold}' ]; do sleep 0.05; done\n"
            "echo \"ran $1 from $(basename \"$here\"): f.txt says "
            "$(cat \"$here/f.txt\")\"\n")
        self.hold.write_text("")
        e = self.env()
        e["PATH"] = f"{self.launchers}:{e['PATH']}"
        run = subprocess.Popen([str(self.launchers / "tjs"), "run"], env=e,
                               stdout=subprocess.PIPE, text=True,
                               stderr=subprocess.STDOUT, cwd=self.d,
                               stdin=subprocess.DEVNULL)
        try:
            self.wait_for(started, run, "the run's start")
            self.set_channels("v0.3.0")
            r = self.upgrade(ok=True)
            self.assertIn("default: v0.3.0  (was v0.2.0; channel stable)",
                          r.stdout)
            # The next command typed runs the new default...
            self.assertEqual(self.runs("taxjson"), "taxjson 0.3.0")
        finally:
            self.hold.unlink()
        out, _ = run.communicate(timeout=120)
        # ...and the run that was going on ended on v0.2.0, whole.
        self.assertEqual(run.returncode, 0, out)
        self.assertEqual(out.strip(), "ran run from v0.2.0: f.txt says 1")
        self.assertEqual(self.git(copy, "describe", "--tags",
                                  "--exact-match"), "v0.2.0")
