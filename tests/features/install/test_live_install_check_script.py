"""The live installer check is a script a hosted machine runs, not this
suite: it needs the network and builds releases with the real pip. Here
only what can be held without either: the script parses, refuses a
wrong line before it does anything, runs an installer FILE as a file in
its scratch home (a stand-in that says how it was started), and its
workflow runs it on hosted Linux and macOS machines of the public
repository alone.

Its steps run here against a made-up world (tests/_support/release_repo.py
`_LiveWorld`): a repository of made-up releases whose installers and
programs are short scripts, no pip. A world that behaves passes every
step; one misbehaving release fails the step that reaches it (backlog
TJ-5633, TJ-5635): the previous release's own installer that makes no
first install; its `tjs upgrade` that leaves the old version answering,
removes or breaks the copy that was the default, or builds this release
without a dependency it added; the line with no option that is not
stable's or whose listing says something is wrong, or a channels.json the
installer refuses; a release without the
version commands left without an installed one that has them; a shim
text changed without its number; a refused --from, --before or
FROM_EXCEPTIONS line (exit 2, before anything is installed).
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from _paths import REPO
from _support.release_repo import (
    WORLD_BREAKS_OLD, WORLD_DROPS_OLD, WORLD_HELPER_UNMARKED,
    WORLD_KEEPS_DEFAULT, WORLD_LATEST, WORLD_NO_FIRST, WORLD_NO_HELPER,
    WORLD_OLD_RECIPE, WORLD_SAYS_WRONG, WORLD_UNBUILDS_OLD, _WORLD_BEFORE,
    _LiveWorld, live_shim, world_installer)

SCRIPT = REPO / "scripts" / "live_install_check.sh"
WORKFLOW = REPO / ".github" / "workflows" / "live-install.yml"
SITE_WORKFLOW = REPO / ".github" / "workflows" / "live-install-site.yml"
# An installer that says how it was started, and fails.
STAND_IN = """\
printf 'source=%s\\n' "${BASH_SOURCE[0]:-}"
printf 'zero=%s\\n' "$0"
printf 'args=%s\\n' "$*"
printf 'home=%s\\n' "$HOME"
printf 'pwd=%s\\n' "$(pwd -P)"
printf 'repo=%s\\n' "${TAXJSON_REPO-unset}"
printf 'pipcache=%s\\n' "${PIP_CACHE_DIR-unset}"
exit 7
"""


class TestTheLiveInstallCheck(unittest.TestCase):

    def run_it(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], text=True,
                              capture_output=True, timeout=60)

    def test_the_script_parses(self):
        r = subprocess.run(["bash", "-n", str(SCRIPT)], text=True,
                           capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_unknown_option_is_refused_with_the_usage(self):
        r = self.run_it("--nope")
        self.assertEqual(r.returncode, 2, r.stderr)
        for option in ("--installer", "--from", "--before", "--keep"):
            self.assertIn(option, r.stderr)

    def test_an_option_without_its_value_is_refused(self):
        self.assertEqual(self.run_it("--release").returncode, 2)

    def test_a_release_that_is_not_one_is_refused_before_anything_runs(self):
        for flag in ("--release", "--from", "--other", "--before"):
            r = self.run_it(flag, "main")
            self.assertEqual(r.returncode, 2, flag)
            self.assertIn("not a release (vX.Y.Z): main", r.stderr, flag)
            self.assertNotIn("scratch folder", r.stderr, flag)

    def stand_in_run(self, *args, installer_text=None):
        """The script with `--installer installer.sh` (a stand-in that
        prints how it was started and exits 7), typed in a folder of its
        own; curl a stand-in that notes any call: nothing is fetched."""
        d = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (d / "bin").mkdir()
        (d / "tmp").mkdir()
        curl = d / "bin" / "curl"
        curl.write_text(f'#!/bin/sh\necho "$@" >> "{d}/curl-called"\n'
                        "exit 1\n")
        curl.chmod(0o755)
        (d / "installer.sh").write_text(installer_text if installer_text
                                        is not None else STAND_IN)
        env = {k: v for k, v in os.environ.items()
               if k not in ("TAXJSON_PYTHON", "LIVE_EXTRA_PATH")}
        env.update(PATH=f"{d}/bin:/usr/bin:/bin", TMPDIR=str(d / "tmp"))
        r = subprocess.run(
            ["bash", str(SCRIPT), "--installer", "installer.sh", *args],
            text=True, capture_output=True, timeout=60, cwd=d, env=env,
            stdin=subprocess.DEVNULL)
        self.assertFalse((d / "curl-called").exists())
        return d, r

    def test_a_missing_or_empty_installer_file_is_refused_first(self):
        for text, said in ((None, "no installer file: nope.sh"),
                           ("", "the installer file is empty: installer.sh")):
            with self.subTest(said=said):
                d, r = self.stand_in_run(
                    *(("--installer", "nope.sh") if text is None else ()),
                    installer_text=text)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(said, r.stderr)
                self.assertNotIn("scratch folder", r.stderr)
                self.assertEqual(list((d / "tmp").iterdir()), [])

    def test_a_repository_it_cannot_read_fails_first(self):
        d, r = self.stand_in_run("--repo", str(Path("/made/up/repo.git")))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL (the releases of /made/up/repo.git): cannot read "
                      "the releases from /made/up/repo.git", r.stdout)
        self.assertNotIn("source=", r.stdout, "no installer has run")

    def test_a_url_installer_is_the_documented_line(self):
        # (fetched, so not run here) its text, one argument of `bash -c`
        code = [line for line in SCRIPT.read_text().splitlines()
                if not line.lstrip().startswith("#")]
        self.assertEqual([line for line in code if "bash -c" in line],
                         ['  RUN_INSTALLER=(bash -c "$TEXT" _)'])

    def test_it_never_passes_the_callers_settings_or_home_on(self):
        text = SCRIPT.read_text()
        self.assertIn('env -i HOME="$h"', text)
        self.assertNotIn("$HOME", text)

    def test_the_workflow_runs_it_on_hosted_machines_of_the_public_repo(self):
        for path in (WORKFLOW, SITE_WORKFLOW):
            with self.subTest(workflow=path.name):
                wf = path.read_text()
                self.assertIn("if: github.repository == 'taxjson/taxjson'", wf)
                self.assertIn("os: [ubuntu-24.04, macos-15]", wf)
                self.assertIn("scripts/live_install_check.sh", wf)
                self.assertNotIn("pull_request", wf)
                self.assertIn('  push:\n    tags: ["v*.*.*"]\n', wf)

    def test_the_gates_run_is_the_releases_own_installer(self):
        # Backlog TJ-5860: the run promote.sh's live_gate reads installs
        # with the tag's own install.sh, from the public repo; on a release
        # tag it names the release alone, so every step of the check runs
        # (the upgrades' earlier releases are the check's own pick). No
        # --repo: it would set TAXJSON_REPO in every home, which no user has,
        # and the release's own tjs would never find its repository as a
        # user's does (the review of 2026-12-09). The site's line, stable's
        # installer, is a workflow of its own.
        own = "scripts/live_install_check.sh --installer install.sh"
        wf = WORKFLOW.read_text()
        self.assertIn(f'{own} --release "$REF_NAME"\n', wf)
        runs = [line.strip() for line in wf.splitlines()
                if line.strip().startswith("bash scripts/live_install_check.sh")]
        self.assertEqual(len(runs), 2)
        self.assertTrue(all(r.startswith(f"bash {own}") for r in runs), runs)
        self.assertFalse([r for r in runs if "--repo" in r], runs)
        site = SITE_WORKFLOW.read_text()
        self.assertIn('bash scripts/live_install_check.sh --release "$REF_NAME"\n', site)
        self.assertNotIn("--installer", site.split("\njobs:", 1)[1])


class TestTheInstallerFileRuns(_LiveWorld):

    def test_an_installer_file_runs_as_a_file_in_the_scratch_home(self):
        world = self.make_world()
        for release, passed in ((True, "--version v2.1.0"),
                                (False, "--channel latest")):
            with self.subTest(passed=passed):
                r, tmp = self.live(installer=STAND_IN, release=release)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("FAIL (the documented line in an empty home): "
                              "the installer exited 7", r.stdout)
                top = re.search(r"scratch folder left: (.*)", r.stderr)
                self.assertIsNotNone(top, r.stderr)
                top = Path(top.group(1))
                self.assertEqual(top.parent, tmp)
                said = dict(line.split("=", 1) for line in r.stdout.splitlines()
                            if re.match(r"^[a-z]+=", line))
                # A copy of the file, in the scratch folder, run by its
                # path: never its text as one argument of `bash -c`.
                copy = str(top / "installer" / "install.sh")
                self.assertEqual(said["source"], copy)
                self.assertEqual(said["zero"], copy)
                self.assertEqual(Path(copy).read_text(), STAND_IN)
                self.assertEqual(said["args"], passed)
                self.assertEqual(said["home"], str(top / "home-a"))
                self.assertEqual(said["pwd"], str(top / "home-a"))
                self.assertEqual(said["repo"], str(world))
                # One pip cache for every home, in the scratch folder.
                self.assertEqual(said["pipcache"], str(top / "pip-cache"))


class TestTheLiveCheckSteps(_LiveWorld):
    """Every step against the made-up world: it passes when the world
    behaves; each misbehaving release fails the step that reaches it, the
    step named, the scratch folder kept."""

    STEPS = ("the releases of ",
             "the documented line in an empty home",
             "tjs versions --json",
             "a demo project computes",
             "a second release beside it: tjs install v2.0.0",
             "tjs uninstall v2.0.0",
             "the shim text and its number (SHIM_API, SHIM_RECORD)",
             "the previous release, v2.0.0, by its own installer",
             "tjs upgrade v2.1.0, run by v2.0.0",
             "a demo project computes on v2.1.0, built by v2.0.0's installer",
             "a demo project computes on v2.0.0, the copy that was the default",
             "the line with no option (stable: v2.0.0)",
             "--version v1.0.0, a release without the version commands "
             "(the helper build)",
             "an install by the installer of v1.0.0",
             "the new line over it: converted, the older folder untouched")
    UPGRADE = "tjs upgrade v2.1.0, run by v2.0.0"
    HELPER = ("--version v1.0.0, a release without the version commands "
              "(the helper build)")

    def test_a_world_that_behaves_passes_every_step(self):
        # (v2.1.0 needs something v2.0.0 did not: an installer builds
        # what the release it builds lists)
        self.make_world(needs={"v2.1.0": "made-up-dependency\n"})
        r, tmp = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        at = [r.stdout.index(f"== {s}") for s in self.STEPS]
        self.assertEqual(at, sorted(at), "the steps in their order")
        self.assertIn("\nPASS: v2.1.0 installed, switched, upgraded to by "
                      "v2.0.0's tjs upgrade; the line with no option "
                      "(v2.0.0); v1.0.0 with a helper; converted from v1.0.0",
                      r.stdout)
        self.assertIn("the same text in each release with shim-api "
                      f"{live_shim()[0]}: v2.0.0, v2.1.0", r.stdout)
        self.assertEqual(list(tmp.iterdir()), [], "nothing left behind")

    def test_the_upgrade_is_run_by_the_previous_releases_installer(self):
        # The path of backlog TJ-5635: v2.0.0's own installer builds
        # v2.1.0 (it marks the copies it builds here).
        mark = ('echo "$1" > "$V/$1/.taxjson-pinned"\n',
                'echo "$1" > "$V/$1/.taxjson-pinned"\n'
                'echo "built by v2.0.0" > "$V/$1/.built-by"\n')
        self.make_world(installers={"v2.0.0": world_installer(edit=[mark])})
        r, tmp = self.live("--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        [top] = list(tmp.iterdir())
        copies = top / "home-u" / ".local" / "share" / "taxjson-versions"
        self.assertEqual((copies / "v2.1.0" / ".built-by").read_text(),
                         "built by v2.0.0\n")
        self.assertFalse((top / "home-a" / ".local" / "share" / "taxjson-versions"
                          / "v2.1.0" / ".built-by").exists())

    def test_the_previous_release_is_installed_by_its_own_installer(self):
        # v2.0.0's installer makes no first install: the step that uses
        # it fails (the installer checked would make one).
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_NO_FIRST])})
        r, tmp = self.live()
        self.assertFails(r, tmp, "the previous release, v2.0.0, by its own "
                         "installer", "the installer of v2.0.0 exited 1")

    def test_an_upgrade_that_leaves_the_old_version_answering_fails(self):
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_KEEPS_DEFAULT])})
        r, tmp = self.live()
        self.assertFails(r, tmp, self.UPGRADE,
                         "tjs --version is v2.0.0 after tjs upgrade v2.1.0")

    def test_an_upgrade_that_removes_the_copy_that_was_the_default_fails(self):
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_DROPS_OLD])})
        r, tmp = self.live()
        self.assertFails(r, tmp, self.UPGRADE,
                         "v2.0.0 is not an installed copy in the listing "
                         "(not listed)")

    def test_an_upgrade_that_breaks_the_copy_that_was_the_default_fails(self):
        # Still listed, but its program gone: it does not answer.
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_BREAKS_OLD])})
        r, tmp = self.live()
        self.assertFails(r, tmp, self.UPGRADE,
                         "TAXJSON_VERSION=v2.0.0 tjs --version is nothing: "
                         "the copy that was the default does not run")

    def test_a_release_the_previous_installer_builds_without_its_dependency_fails(self):
        # v2.1.0 needs a dependency v2.0.0's recipe does not build: it
        # answers --version and lists, and only a computation shows it.
        self.make_world(installers={"v2.0.0": world_installer(edit=[WORLD_OLD_RECIPE])},
                        needs={"v2.1.0": "made-up-dependency\n"})
        r, tmp = self.live()
        self.assertFails(r, tmp, "a demo project computes on v2.1.0, built by "
                         "v2.0.0's installer", "tjs run exited 1")
        self.assertIn("ModuleNotFoundError: what 2.1.0 needs is not built", r.stderr)

    def test_an_upgrade_that_breaks_what_the_previous_copy_computes_with_fails(self):
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_UNBUILDS_OLD])})
        r, tmp = self.live()
        self.assertFails(r, tmp, "a demo project computes on v2.0.0, the copy "
                         "that was the default", "tjs run exited 1")

    def test_the_upgrade_starts_from_the_newest_earlier_release_with_the_commands(self):
        # v2.0.5 has no version commands; v2.0.7 (a tag on main that is
        # no release) and v2.0.9 (an annotated tag off main) are no
        # releases: v2.0.0 is the one, and neither of the two is held to
        # the shim text of its number.
        api, shim = live_shim()
        other = world_installer(shim=shim.replace("#!/bin/sh\n", "#!/bin/sh\n# other\n", 1))
        self.make_world(extra=[("v2.0.5", world_installer(), False, "release"),
                               ("v2.0.7", other, True, "lightweight"),
                               ("v2.0.9", other, True, "off-main")])
        r, tmp = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("releases: v1.0.0 v2.0.0 v2.0.5 v2.1.0\n", r.stdout)
        self.assertIn("== the previous release, v2.0.0, by its own installer ==",
                      r.stdout)
        self.assertIn(f"the same text in each release with shim-api {api}: "
                      "v2.0.0, v2.0.5, v2.1.0\n", r.stdout)

    def test_without_an_earlier_release_with_the_commands_the_upgrade_is_said_skipped(self):
        self.make_world()
        r, tmp = self.live("--release", "v2.0.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("== tjs upgrade from the previous release ==\nskipped: "
                      "no release before v2.0.0 has the version commands\n",
                      r.stdout)
        self.assertIn("\nPASS: v2.0.0 installed, switched, no upgrade (no "
                      "release before v2.0.0 has the version commands);",
                      r.stdout)

    # Backlog TJ-5838: stable names v2.0.0, the newest earlier release with
    # the version commands is v2.0.5. Both upgrades run, the previous
    # release's first, each in a home of its own: stable's users take the
    # second once v2.1.0 is promoted, by stable's own installer.
    STABLE_STEPS = ("the previous release, v2.0.5, by its own installer",
                    "tjs upgrade v2.1.0, run by v2.0.5",
                    "a demo project computes on v2.1.0, built by v2.0.5's installer",
                    "the release stable names, v2.0.0, by its own installer",
                    "tjs upgrade v2.1.0, run by v2.0.0",
                    "a demo project computes on v2.1.0, built by v2.0.0's installer",
                    "a demo project computes on v2.0.0, the copy that was the default",
                    "the line with no option (stable: v2.0.0)")

    def test_the_upgrade_from_the_release_stable_names_runs_too(self):
        self.make_world(extra=[("v2.0.5", world_installer(), True, "release")])
        r, tmp = self.live("--keep")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        at = [r.stdout.index(f"== {s} ==") for s in self.STABLE_STEPS]
        self.assertEqual(at, sorted(at), "the steps in their order")
        self.assertIn("\nPASS: v2.1.0 installed, switched, upgraded to by v2.0.5's tjs upgrade and "
                      "upgraded to by v2.0.0's tjs upgrade (the release stable names); the line with "
                      "no option (v2.0.0);", r.stdout)
        [top] = list(tmp.iterdir())
        for home, was in (("home-u", "v2.0.5"), ("home-u2", "v2.0.0")):
            copies = top / home / ".local" / "share" / "taxjson-versions"
            self.assertEqual(sorted(p.name for p in copies.iterdir() if p.name.startswith("v")),
                             sorted([was, "v2.1.0"]), home)

    def test_stable_from_names_the_release_the_upgrade_from_stable_starts_from(self):
        # The cut gives the public file's stable (users on stable have it),
        # which can differ from main's (the review of 2026-12-09): main
        # names v2.0.5 here, the given one v2.0.0.
        self.make_world(extra=[("v2.0.5", world_installer(), True, "release")], stable="v2.0.5")
        r, tmp = self.live("--stable-from", "v2.0.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("== the release stable names, v2.0.0, by its own installer ==", r.stdout)
        self.assertIn("== the line with no option (stable: v2.0.5) ==", r.stdout)
        self.clear_live_tmp()
        r, tmp = self.live("--stable-from", "main")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("not a release (vX.Y.Z): main", r.stderr)

    def test_stables_installer_that_cannot_upgrade_fails_the_check(self):
        self.make_world(extra=[("v2.0.5", world_installer(), True, "release")],
                        installers={"v2.0.0": world_installer(edit=[WORLD_KEEPS_DEFAULT])})
        r, tmp = self.live()
        self.assertFails(r, tmp, "tjs upgrade v2.1.0, run by v2.0.0",
                         "tjs --version is v2.0.0 after tjs upgrade v2.1.0")
        self.assertIn("== a demo project computes on v2.0.5, the copy that was the default ==", r.stdout)

    def test_a_recorded_exception_skips_stables_upgrade_loudly(self):
        self.make_world(extra=[("v2.0.5", world_installer(), True, "release")],
                        installers={"v2.0.0": world_installer(edit=[WORLD_KEEPS_DEFAULT])})
        r, tmp = self.live(script_edit=self.EXCEPT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("== tjs upgrade from the release stable names, v2.0.0 ==\n\nWARNING: the upgrade "
                      "from v2.0.0 to v2.1.0 is NOT checked: v2.0.0 is a recorded exception", r.stdout)
        self.assertIn("\nPASS: v2.1.0 installed, switched, upgraded to by v2.0.5's tjs upgrade and the "
                      "upgrade from v2.0.0 NOT checked (FROM_EXCEPTIONS: made up: its installer cannot "
                      "move a default) (the release stable names);", r.stdout)

    def test_a_stable_without_the_commands_has_no_upgrade_to_check(self):
        self.make_world(stable="v1.0.0")
        r, tmp = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("\nstable, v1.0.0, has no version commands, so no tjs upgrade: its users take the "
                      "line with no option (below)\n", r.stdout)
        self.assertNotIn("the release stable names", r.stdout)

    def test_each_from_runs_and_replaces_the_defaults(self):
        self.make_world(extra=[("v2.0.5", world_installer(), True, "release"),
                               ("v2.0.6", world_installer(), True, "release")])
        r, tmp = self.live("--from", "v2.0.0", "--from", "v2.0.5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("upgraded to by v2.0.0's tjs upgrade and upgraded to by v2.0.5's tjs upgrade; ",
                      r.stdout)
        # Each step says what named its release (the review of 2026-12-09):
        # --from, not "the previous release".
        for v in ("v2.0.0", "v2.0.5"):
            self.assertIn(f"== the release --from names, {v}, by its own installer ==", r.stdout)
        self.assertNotIn("== the previous release", r.stdout)
        self.assertNotIn("v2.0.6, by its own installer", r.stdout)
        self.assertNotIn("the release stable names", r.stdout)
        self.clear_live_tmp()
        r, tmp = self.live("--from", "v2.0.5", "--from", "v1.0.0")
        self.assertCannotStart(r, "v1.0.0 has no version commands, so no tjs upgrade (--from)")

    EXCEPT = ('FROM_EXCEPTIONS="\n"\n',
              'FROM_EXCEPTIONS="\nv2.0.0 made up: its installer cannot move a default\n"\n')

    def test_a_recorded_exception_skips_the_upgrade_loudly(self):
        # v2.0.0's installer would fail the upgrade; its line in
        # FROM_EXCEPTIONS lets the cut through, said.
        self.make_world(installers={
            "v2.0.0": world_installer(edit=[WORLD_KEEPS_DEFAULT])})
        r, tmp = self.live(script_edit=self.EXCEPT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("\nWARNING: the upgrade from v2.0.0 to v2.1.0 is NOT checked: "
                      "v2.0.0 is a recorded exception (FROM_EXCEPTIONS in "
                      "scripts/live_install_check.sh): made up: its installer "
                      "cannot move a default\n", r.stdout)
        self.assertIn("\nPASS: v2.1.0 installed, switched, the upgrade from "
                      "v2.0.0 NOT checked (FROM_EXCEPTIONS: made up: its "
                      "installer cannot move a default);", r.stdout)
        self.assertNotIn("== the previous release", r.stdout)
        # --from names it all the same: then it runs, and fails.
        self.clear_live_tmp()
        r, tmp = self.live("--from", "v2.0.0", script_edit=self.EXCEPT)
        self.assertFails(r, tmp, self.UPGRADE, "tjs --version is v2.0.0")

    def test_an_exception_line_it_cannot_read_is_refused_first(self):
        self.make_world()
        for line in ("v2.0.0", "2.0.0 made up: no v", "main made up"):
            with self.subTest(line=line):
                r, tmp = self.live(script_edit=(
                    'FROM_EXCEPTIONS="\n"\n', f'FROM_EXCEPTIONS="\n{line}\n"\n'))
                self.assertCannotStart(r, "FROM_EXCEPTIONS (scripts/"
                                       "live_install_check.sh): '")

    def test_the_shipped_exceptions_are_each_a_release_and_why(self):
        text = SCRIPT.read_text(encoding="utf-8")
        block = re.search(r'^FROM_EXCEPTIONS="\n(.*?)^"$', text, re.M | re.S)
        self.assertIsNotNone(block)
        for line in block.group(1).splitlines():
            self.assertRegex(line, r"^v\d+\.\d+\.\d+ \S")

    def test_a_from_release_it_cannot_upgrade_from_is_refused_first(self):
        self.make_world()
        for args, why in (
                (("--from", "v1.0.0"),
                 "v1.0.0 has no version commands, so no tjs upgrade (--from)"),
                (("--from", "v1.9.9"), f"v1.9.9 is not a release of {self.world} (--from)"),
                (("--from", "v2.1.0"), "--from v2.1.0 is not older than v2.1.0")):
            with self.subTest(args=args):
                r, tmp = self.live(*args)
                self.assertCannotStart(r, why)
        # Without --release, the release is known once installed: then
        # the step says it.
        self.clear_live_tmp()
        r, tmp = self.live("--from", "v2.1.0", release=False)
        self.assertFails(r, tmp, "the release --from names, v2.1.0, by its own installer",
                         "--from v2.1.0 is not older than v2.1.0")

    def test_a_stable_from_it_cannot_upgrade_from_is_refused_first(self):
        """As --from (the third review of 2026-12-09): a --stable-from that
        names no release of the repository, or one not older than the
        release, was passed over without a word, and so was one given with
        --from, which replaces the default upgrades."""
        self.make_world()
        for args, why in (
                (("--stable-from", "v1.9.9"), f"v1.9.9 is not a release of {self.world} (--stable-from)"),
                (("--stable-from", "v2.1.0"), "--stable-from v2.1.0 is not older than v2.1.0"),
                (("--from", "v2.0.0", "--stable-from", "v2.0.0"),
                 "--stable-from names the start of the default upgrade from stable, and --from replaces "
                 "the default upgrades: name v2.0.0 with --from instead")):
            with self.subTest(args=args):
                r, tmp = self.live(*args)
                self.assertCannotStart(r, why)
        # Without --release, the release is known once installed: then
        # the step says it.
        self.clear_live_tmp()
        r, tmp = self.live("--stable-from", "v2.1.0", release=False)
        self.assertFails(r, tmp, "tjs upgrade from the release stable names, v2.1.0",
                         "--stable-from v2.1.0 is not older than v2.1.0")

    def test_the_line_with_no_option_installs_stable(self):
        self.make_world()
        r, tmp = self.live(installer=world_installer(edit=[WORLD_LATEST]))
        self.assertFails(r, tmp, "the line with no option (stable: v2.0.0)",
                         "tjs --version is v2.1.0; channels.json on main "
                         "names v2.0.0 for stable")

    def test_a_channels_json_the_installer_refuses_fails_the_line_with_no_option(self):
        # TJ-5726: channels.json is read as the installer reads it; the
        # check took any JSON (`"stable": "main"` as stable main, null as
        # None) and said "names no stable release" of one it could not load.
        self.make_world(stable="main")
        r, tmp = self.live()
        self.assertFails(r, tmp, "the line with no option (stable: none named)",
                         "channels.json on main is not a JSON object naming a vX.Y.Z "
                         "release for stable and beta: the installer refuses it")

    def test_the_line_with_no_option_is_listed_right(self):
        self.make_world()
        r, tmp = self.live(installer=world_installer(edit=[WORLD_SAYS_WRONG]))
        self.assertFails(r, tmp, "the line with no option (stable: v2.0.0)",
                         "the listing says what is wrong: made up: the "
                         "launcher is not the default one")

    def test_a_release_without_the_commands_gets_one_that_has_them(self):
        self.make_world()
        for edit, why in (
                (WORLD_NO_HELPER, "tjs versions --json exited "),
                (WORLD_HELPER_UNMARKED, "no installed release beside v1.0.0 "
                                        "runs the version commands (the "
                                        "manager: v2.1.0, ok)")):
            with self.subTest(why=why):
                self.clear_live_tmp()
                r, tmp = self.live(installer=world_installer(edit=[edit]))
                self.assertFails(r, tmp, self.HELPER, why)

    def test_a_stable_without_the_commands_is_the_helper_build(self):
        # stable is v1.0.0: the line with no option builds the helper,
        # checked there; the --version step is that one.
        self.make_world(stable="v1.0.0")
        r, tmp = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"== {self.HELPER} ==\ncovered by the line with no option: "
                      "stable, v1.0.0, has no version commands either", r.stdout)
        self.assertIn("; the line with no option (v1.0.0); the helper build "
                      "with stable (v1.0.0); converted from v1.0.0", r.stdout)
        self.clear_live_tmp()
        r, tmp = self.live(installer=world_installer(edit=[WORLD_HELPER_UNMARKED]))
        self.assertFails(r, tmp, "the line with no option (stable: v1.0.0)",
                         "no installed release beside v1.0.0 runs the version "
                         "commands")

    # The installer checked writes into the older install's folder when it
    # runs over the layout before the copies (the conversion step's home).
    TOUCHES_OLDER = ('# the default moves\n',
                     '[ ! -d "$HOME/.local/share/taxjson" ] '
                     '|| echo made-up > "$HOME/.local/share/taxjson/touched"\n'
                     '# the default moves\n')

    def test_a_conversion_that_changes_the_older_folder_names_its_step(self):
        # The audit of 2026-12-05 (install, finding 2): the step's `diff |
        # head` under `set -euo pipefail` ended the check before its FAIL
        # line, so the cut could only say it stopped before a verdict.
        self.make_world()
        r, tmp = self.live(installer=world_installer(edit=[self.TOUCHES_OLDER]))
        self.assertFails(r, tmp, "the new line over it: converted, the older folder untouched",
                         "the older install's folder changed (above)")
        diff = r.stdout[r.stdout.index("== the new line over it"):r.stdout.index("\nFAIL (")]
        self.assertIn("touched", diff, "the listing's difference, above the verdict")

    def test_a_before_release_with_copies_or_the_commands_is_refused_first(self):
        # v1.1.0: the installer from before the copies, the commands in.
        self.make_world(extra=[("v1.1.0", _WORLD_BEFORE, True, "release")])
        for before, why in (
                ("v2.0.0", "v2.0.0's installer already builds copies: name "
                           "an older release with --before"),
                ("v1.1.0", "v1.1.0 has the version commands: name a release "
                           "without them with --before"),
                ("v1.0.1", f"v1.0.1 is not a release of {self.world} (--before)")):
            with self.subTest(before=before):
                r, tmp = self.live("--before", before)
                self.assertCannotStart(r, why)


class TestTheShimTextAndItsNumber(_LiveWorld):
    """A shim number stands for one text (the check's SHIM_RECORD): the
    installer the check runs, and every release with its number, hold to
    it; a release with another number is not compared."""

    STEP = "the shim text and its number (SHIM_API, SHIM_RECORD)"

    def setUp(self):
        super().setUp()
        self.api, self.shim = live_shim()
        self.other = self.shim.replace("#!/bin/sh\n", "#!/bin/sh\n# another text\n", 1)
        self.assertNotEqual(self.other, self.shim)

    def assertShimFails(self, r, tmp, why):
        self.assertFails(r, tmp, self.STEP, why)

    def test_a_text_changed_without_its_number_fails(self):
        self.make_world()
        r, tmp = self.live(installer=world_installer(shim=self.other))
        self.assertShimFails(r, tmp, "the shim text of the installer of v2.1.0 "
                             "(sha256 ")
        self.assertIn(f"is not the one recorded for shim-api {self.api} (",
                      r.stdout)
        self.assertNotIn("== the previous release", r.stdout)

    def test_a_released_text_under_the_same_number_fails(self):
        # The record's line edited to a new text, the number kept: the
        # copies v2.0.0's installer wrote keep its text for good.
        self.make_world(installers={"v2.0.0": world_installer(shim=self.other)})
        r, tmp = self.live()
        self.assertShimFails(r, tmp, "v2.0.0's installer writes another shim "
                             f"text under the same shim-api {self.api} (sha256 ")
        self.assertIn("bump SHIM_API", r.stdout)

    def test_a_new_number_needs_its_line(self):
        self.make_world()
        r, tmp = self.live(installer=world_installer(api=self.api + 90))
        self.assertShimFails(r, tmp, f"shim-api {self.api + 90} of the "
                             "installer of v2.1.0 has no line in SHIM_RECORD")

    def test_an_earlier_number_with_another_text_is_not_compared(self):
        self.make_world(installers={
            "v2.0.0": world_installer(api=self.api - 1, shim=self.other)})
        r, tmp = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"the same text in each release with shim-api {self.api}: "
                      "v2.1.0\n", r.stdout)


if __name__ == "__main__":
    unittest.main()
