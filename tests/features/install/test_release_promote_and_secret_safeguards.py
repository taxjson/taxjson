"""Release safeguards (owner-approved, 2026-10-09).

scripts/release.sh tags a release on the dev repo only after its notes
(the CHANGELOG section the public repo's release.yml publishes) passed
`scripts/check-pii.sh --message`. Every remote here is a local
temporary repository and `gh` is a stub on PATH that only records what
it was asked: nothing touches the network. Every "private" value is
synthetic and assembled at run time.

Formerly: test_fix_release_safeguards
"""
import json
import os
import re
import shutil
import subprocess
import unittest
from _support.release_house_stand_in import HOUSE_STUB, LAND_WAITS
from _support.release_repo import (REPO, _NAME, _Sandbox, _ReleaseRepo, _public_api,
                                  LIVE_WORKFLOW, PUBLIC_URL, live_api, public_remote)

_Z = "0" * 40

# A money amount with thousands separators and cents, built at run time.
_AMOUNT = "4" + ",321.09"


class TestReleaseNotes(_ReleaseRepo):
    def test_prepare_lands_the_version_commit_and_the_cut_tags_it(self):
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('version = "0.2.0"', self.origin_version())
        self.assertFalse(self.origin_tags(), "prepare never tags")
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.assertFalse([c for c in self.gh_calls() if c[0] == "release"])
        self.assertIn("Once it has passed, cut the release: "
                      "scripts/release.sh v0.2.0", r.stdout)
        vc = self.git(self.dev, "rev-parse", "HEAD")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s"),
                         "release v0.2.0")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.origin_tags(), "the tag is pushed")
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"),
                         vc, "the tag names the version commit")
        self.assertEqual(self.git(self.dev, "cat-file", "-t", "v0.2.0"), "tag")
        # CI was asked about exactly that commit's push to main.
        self.assertEqual(self.ci_paths(), [
            "repos/taxjson/taxjson/actions/workflows/tests.yml/runs"
            f"?head_sha={vc}&event=push&branch=main&per_page=1"])
        self.assertIn("CI passed on the version commit of v0.2.0", r.stdout)
        self.assertIn("tagged v0.2.0 on the dev repo", r.stdout)
        # The GitHub release is the public repo's release.yml's job, from
        # the notes release-notes.sh prints for the tagged CHANGELOG.
        self.assertFalse([c for c in self.gh_calls() if c[0] == "release"])
        self.assertEqual(self.notes_left(), [])
        self.assertEqual(self.git(self.public, "tag", "-l", "v0.2.0"), "",
                         "nothing is pushed to the public repo")
        self.git(self.dev, "checkout", "-q", "v0.2.0")
        notes = subprocess.run(
            ["bash", "scripts/release-notes.sh", "v0.2.0"], cwd=self.dev,
            capture_output=True, text=True, env=self.env).stdout
        self.git(self.dev, "checkout", "-q", "main")
        self.assertEqual(notes, "- **Faster runs** — the books build in "
                                "half the time.\n- Fix a typo.\n")
        # Prepared twice is a no-op that names the next step.
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("v0.2.0 already exists on origin", r.stdout)

    def test_names_the_github_repository(self):
        self.env["TAXJSON_SLUG"] = "example/taxjson"
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.ci_paths()[0].startswith(
            "repos/example/taxjson/actions/"))

    def test_notes_option_is_gone(self):
        notes = self.d / "my-notes.md"
        notes.write_text("Hand-written notes.\n")
        for args in (("--prepare", "--notes", str(notes)),
                     (f"--notes={notes}",)):
            r = self.release("0.2.0", *args)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("--notes is gone", r.stdout)
        self.assertNotIn("0.2.0", self.origin_version())

    def test_a_scan_hit_stops_before_anything_is_pushed(self):
        # The CHANGELOG section carries an amount and, in a second run, a
        # denylisted name.
        start = self.origin_version()
        for text in (f"- Total {_AMOUNT} moved.\n", f"- Thanks {_NAME}.\n"):
            self.commit_changelog(text)
            r = self.prepare()
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("release notes REFUSED", r.stdout)
            self.assertNotIn(_AMOUNT, r.stdout + r.stderr)
            self.assertNotIn(_NAME, r.stdout + r.stderr)
            self.assertEqual(self.origin_version(), start)
            self.git(self.dev, "checkout", "-q", "--", ".")
        self.assertEqual(self.notes_left(), [])
        # The cut scans the notes again before it tags: a name added to
        # the denylist after the version commit was prepared.
        self.deny.write_text("# test denylist\n")
        self.commit_changelog(f"- Faster.\n- Thanks {_NAME}.\n")
        self.prepared()
        self.ci()
        self.deny.write_text(f"# test denylist\n{_NAME}\n")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("release notes REFUSED", r.stdout)
        self.assertNotIn(_NAME, r.stdout + r.stderr)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")

    def test_empty_section_is_refused(self):
        self.commit_changelog("")
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("release notes are empty", r.stdout)
        self.assertNotIn("0.2.0", self.origin_version())

    def test_prepare_names_the_upgrade_notes(self):
        # Audit 2026-10-22 #9: the notes written since the last release
        # went out under "### Unreleased". With no such heading the file
        # is left as it is.
        up = self.dev / "docs" / "upgrading.md"
        old = "## Changes\n\n### v0.1.0\n\n- Old note.\n"
        up.write_text(old)
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "notes")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        self.assertEqual(self.git(self.dev, "show", "origin/main:docs/upgrading.md"),
                         old.rstrip("\n"))
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")

    def test_prepare_promotes_the_unreleased_upgrade_notes(self):
        up = self.dev / "docs" / "upgrading.md"
        up.write_text("## Changes\n\n### Unreleased\n\n- New note.\n\n"
                      "### v0.1.0\n\n- Old note.\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "notes")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        doc = self.git(self.dev, "show", "origin/main:docs/upgrading.md")
        self.assertIn("### v0.2.0\n\n- New note.\n\n### v0.1.0", doc)
        self.assertNotIn("Unreleased", doc)
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s"),
                         "release v0.2.0")

    def test_the_cut_needs_gh_before_it_tags(self):
        # Preparing needs no gh (the test origin takes direct pushes).
        r = self.prepare(path=self.path_without("gh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.release("v0.2.0", path=self.path_without("gh"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("gh is not installed", r.stdout)
        self.assertIn("nothing tagged", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.env["GH_STUB_AUTH"] = "fail"
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not logged in (gh auth login)", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertFalse([c for c in self.gh_calls() if c[0] == "release"])


class TestReleaseCutGates(_ReleaseRepo):
    """The cut tags only a version commit on origin's main that GitHub CI
    passed on (the run for its push to main)."""

    def assertNothingTagged(self, r, needle):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stdout + r.stderr)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.assertFalse([c for c in self.gh_calls() if c[0] == "release"])

    def test_no_version_commit_yet(self):
        self.ci()
        self.assertNothingTagged(self.release("v0.2.0"),
                                 "no version commit for v0.2.0 on main")
        self.assertFalse(self.ci_paths(), "refused before asking CI")

    def test_red_missing_or_running_ci(self):
        vc = self.prepared()
        self.ci(("completed", "failure"))
        self.assertNothingTagged(
            self.release("v0.2.0"),
            "CI failed on the version commit of v0.2.0 (failure): "
            "https://github.com/taxjson/taxjson/actions/runs/4242")
        f = self.d / "api.json"
        f.write_text(json.dumps({"actions/workflows/tests.yml/runs":
                                 {"workflow_runs": []}}))
        self.assertNothingTagged(self.release("v0.2.0"),
                                 f"No tests.yml run for the version commit "
                                 f"of v0.2.0 ({vc[:9]}) on a push to main")
        self.ci(("in_progress", None), then=("completed", "failure"))
        r = self.release("v0.2.0")
        self.assertIn("still running", r.stdout)
        self.assertNothingTagged(r, "CI failed on the version commit of "
                                 "v0.2.0 (failure)")
        self.ci(("in_progress", None))     # the run can no longer be read
        r = self.release("v0.2.0")
        self.assertNothingTagged(r, "Could not ask GitHub about CI")
        self.ci(("in_progress", None), then=("completed", "success"))
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any(c[0] == "api" and "repos/taxjson/taxjson/actions/runs/4242" in c
                            for c in self.gh_calls()), self.gh_calls())
        self.assertFalse([c for c in self.gh_calls() if c[:2] == ["run", "watch"]])
        self.assertTrue(self.origin_tags())

    def test_local_main_must_be_origin_main(self):
        self.prepared()
        self.ci()
        (self.dev / "wip.txt").write_text("wip\n")
        self.git(self.dev, "add", "wip.txt")
        self.git(self.dev, "commit", "-q", "-m", "wip")
        self.assertNothingTagged(self.release("v0.2.0"),
                                 "local main is not origin/main (1 commit(s) "
                                 "ahead, 0 behind)")

    def test_tags_the_version_commit_not_later_ones(self):
        vc = self.prepared()
        (self.dev / "later.txt").write_text("later\n")
        self.git(self.dev, "add", "later.txt")
        self.git(self.dev, "commit", "-q", "-m", "later work")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("main has 1 later commit(s); they are not in v0.2.0",
                      r.stdout)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"),
                         vc)
        self.assertIn(f"head_sha={vc}&", self.ci_paths()[0])

    def test_a_rebase_merged_version_commit_is_found_by_content(self):
        # GitHub's rebase merge gives the landed commit a new id: the cut
        # finds it by what it changed, and asks CI about the landed id.
        vc = self.prepared()
        other = self.d / "other"
        self.git(self.d, "clone", "-q", str(self.origin), str(other))
        self.git(other, "reset", "-q", "--hard", "HEAD~1")
        env = dict(self.env, GIT_COMMITTER_NAME="GitHub",
                   GIT_COMMITTER_EMAIL="rebase@example.com",
                   GIT_COMMITTER_DATE="2030-01-01T00:00:00Z")
        r = subprocess.run(["git", "cherry-pick", vc], cwd=other,
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        landed = self.git(other, "rev-parse", "HEAD")
        self.assertNotEqual(landed, vc)
        self.git(other, "push", "-q", "-f", "origin", "main")
        self.git(self.dev, "fetch", "-q", "origin")
        self.git(self.dev, "reset", "-q", "--hard", "origin/main")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"),
                         landed)
        self.assertIn(f"head_sha={landed}&", self.ci_paths()[0])

    def test_the_tag_must_be_free(self):
        self.prepared()
        self.ci()
        self.git(self.dev, "tag", "-a", "v0.2.0", "-m", "taxjson v0.2.0")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("v0.2.0 already exists in this clone (not on origin)",
                      r.stdout)
        self.git(self.dev, "push", "-q", "origin", "v0.2.0")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("v0.2.0 already exists on origin", r.stdout)
        # A tag name the public repo has is used for good, even when the
        # dev repo has lost it.
        self.git(self.dev, "push", "-q", str(self.public), "v0.2.0")
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/v0.2.0")
        self.git(self.dev, "tag", "-d", "v0.2.0")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("v0.2.0 already exists on the public repo", r.stdout)

    def test_the_public_remote_is_needed(self):
        self.prepared()
        self.ci()
        self.git(self.dev, "remote", "remove", "public")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("no remote 'public' for the public repo", r.stdout)
        self.assertFalse(self.origin_tags())

    def test_prepare_only_options_are_refused_by_the_cut(self):
        for opt in ("--fresh-gate", "--gate-max-age=3"):
            r = self.release("v0.2.0", opt)
            self.assertEqual(r.returncode, 1)
            self.assertIn("belong to --prepare", r.stdout)


class TestReleaseNeedsItsGate(_ReleaseRepo):
    """release.sh refuses a checkout without its pre-push PII gate (or
    the land hook, or github-ci.sh), a checkout with no house.toml, and a
    machine with no `house` command; and the gate runs through bash (a lost
    executable bit does not skip it)."""

    def test_missing_gate_refuses_before_anything(self):
        start = self.origin_version()
        for f in ("hooks/pre-push", "check-pii.sh", "hooks/land", "github-ci.sh",
                  "release-versions.sh"):
            with self.subTest(missing=f):
                p = self.dev / "scripts" / f
                saved = p.read_bytes()
                p.unlink()
                for args in (("--prepare",), ()):
                    r = self.release("v0.2.0", *args)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn(f"scripts/{f} is missing", r.stdout)
                    if f == "release-versions.sh":   # (what it holds: the version rules and the tripwire's read)
                        self.assertIn("the tripwire's read, kit_evidence", r.stdout)
                self.assertEqual(self.origin_version(), start)
                self.assertFalse(self.origin_tags())
                p.write_bytes(saved)

    def test_no_house_toml_or_no_house_command_refuses_before_anything(self):
        start = self.origin_version()
        for args in (("--prepare",), ()):
            r = self.release("v0.2.0", *args, path=self.path_without("house"))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("no house command on PATH", r.stdout)
        (self.dev / "house.toml").unlink()
        for args in (("--prepare",), ()):
            r = self.release("v0.2.0", *args)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("house.toml is missing", r.stdout)
        self.assertEqual(self.origin_version(), start)
        self.assertFalse(self.origin_tags())

    def test_gate_runs_without_its_executable_bit(self):
        hook = self.dev / "scripts" / "hooks" / "pre-push"
        hook.write_text("echo 'stub gate ran' >&2\nexit 1\n")
        hook.chmod(0o644)
        self.git(self.dev, "commit", "-q", "-am", "non-executable hook")
        self.git(self.dev, "push", "-q", "origin", "main")
        start = self.origin_version()
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("stub gate ran", r.stderr)
        self.assertIn("pre-push gate refused", r.stderr)
        self.assertIn("NOT on main", r.stdout)
        self.assertEqual(self.origin_version(), start)

    def test_the_cut_runs_the_gate_on_the_tag(self):
        # A refused tag is deleted again, nothing pushed.
        self.prepared()
        self.ci()
        hook = self.dev / "scripts" / "hooks" / "pre-push"
        self.git(self.dev, "update-index", "--assume-unchanged",
                 "scripts/hooks/pre-push")
        hook.write_text("echo 'stub gate ran' >&2\nexit 1\n")
        hook.chmod(0o644)
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("pre-push PII gate refused the tag", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")


class TestTheCutRunsTheInstallerForReal(_ReleaseRepo):
    """TJ-5633: the cut runs scripts/live_install_check.sh on the version
    commit's own install.sh, against a bare clone of the checkout that
    holds the new tag, before it pushes the tag. The check here is the
    fixture's stand-in (_support/release_repo.py): the real one needs the
    network."""

    def setUp(self):
        super().setUp()
        self.log = self.d / "live"
        self.env["LIVE_STUB_LOG"] = str(self.log)

    def logged(self, what):
        return (self.d / f"live.{what}").read_text().splitlines()

    def live_folders(self):
        return sorted(p.name for p in self.d.glob("taxjson-release-live-*"))

    def assertNothingPushed(self, r, kept=False):
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "",
                         "the local tag is deleted again")
        self.assertEqual(self.notes_left(), [])
        if not kept:
            self.assertEqual(self.live_folders(), [])
            return
        # A failed check: its output and its own scratch folder are kept,
        # named in the message; the bare clone and the installer go.
        # (Its steps, and which of them fails, are the check's:
        # test_live_install_check_script.py runs them.)
        [name] = self.live_folders()
        folder = self.d / name
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["check.log", "tmp"])
        self.assertEqual([p.name for p in (folder / "tmp").iterdir()],
                         ["taxjson-live.000000"])
        self.assertIn(f"are kept in {folder}: remove it once read", r.stdout)

    def test_a_passing_check_on_a_bare_clone_with_the_tag_then_the_push(self):
        vc = self.prepared()
        self.ci()
        self.env["TAXJSON_PYTHON"] = "/made-up/bin/python3"
        self.env["TAXJSON_VERSIONS_DIR"] = str(self.d / "made-up-versions")
        self.env["LIVE_EXTRA_PATH"] = str(self.d / "made-up-stand-ins")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.origin_tags(), "the tag is pushed")
        args = self.logged("args")
        self.assertEqual(args[args.index("--release") + 1], "v0.2.0")
        repo = args[args.index("--repo") + 1]
        installer = args[args.index("--installer") + 1]
        self.assertEqual(sorted(args[::2]), ["--installer", "--release", "--repo", "--stable-from"])
        # The upgrade from stable starts from the public file's stable (the
        # review of 2026-12-09), not this checkout's main's: here both v0.1.0.
        self.assertEqual(args[args.index("--stable-from") + 1], "v0.1.0")
        self.assertEqual(self.logged("bare"), ["true"])
        # The new tag on the version commit, and the older release.
        start = self.git(self.dev, "rev-parse", "v0.1.0^{commit}")
        self.assertEqual(self.logged("tags"), [f"v0.1.0 tag {start}",
                                               f"v0.2.0 tag {vc}"])
        self.assertNotIn("refs/tags/v0.2.0", "\n".join(self.logged("origin")),
                         "the check runs before the tag is pushed")
        # Its main is origin's, with the channels.json there: what the
        # check's line with no option installs (stable), and the history
        # the upgrade's earlier release and the conversion's come from.
        self.assertEqual(self.logged("main"),
                         [self.git(self.dev, "rev-parse", "origin/main")])
        self.assertEqual(self.logged("channels"), self.git(
            self.dev, "show", "origin/main:channels.json").splitlines())
        # Its own temporary folder, gone afterwards.
        for p in (repo, installer):
            self.assertTrue(p.startswith(str(self.d / "taxjson-release-live-v0.2.0.")), p)
            self.assertFalse(os.path.exists(p), p)
        self.assertEqual(self.live_folders(), [])
        # No TAXJSON_* setting of the caller reaches it but the
        # interpreter the installer builds with; no tools put in front of
        # its PATH (a stand-in pip would pass a broken installer).
        self.assertEqual(self.logged("env"),
                         ["TAXJSON_PYTHON=/made-up/bin/python3"])
        # Said before it starts: the network, minutes.
        step = r.stdout.index("== the installer of v0.2.0, run for real")
        self.assertIn("it needs the network (pip) and about eleven pip builds, tens of minutes",
                      r.stdout)
        self.assertLess(step, r.stdout.index("== the documented line in an empty home =="))
        self.assertLess(r.stdout.index("PASS: a stand-in"),
                        r.stdout.index("tagged v0.2.0 on the dev repo"))

    def test_a_failed_check_pushes_nothing_and_names_its_step(self):
        self.prepared()
        self.ci()
        # (the step of the upgrade every existing user takes: the earlier
        # release's tjs upgrade left that release answering)
        self.env["LIVE_STUB_FAIL"] = ("FAIL (tjs upgrade v0.2.0, run by v0.1.0): "
                                      "tjs --version is v0.1.0 after tjs upgrade v0.2.0")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNothingPushed(r, kept=True)
        self.assertIn("the live installer check FAILED on the installer of v0.2.0 — "
                      "FAIL (tjs upgrade v0.2.0, run by v0.1.0): tjs --version is "
                      "v0.1.0 after tjs upgrade v0.2.0", r.stdout)
        self.assertIn("The tag v0.2.0 was NOT pushed", r.stdout)
        self.assertIn("a network failure stops it too", r.stdout)
        self.assertIn("scripts/release.sh v0.2.1 --prepare", r.stdout)
        self.assertNotIn("tagged v0.2.0", r.stdout)
        # The network back (the check passes): the same cut tags it.
        del self.env["LIVE_STUB_FAIL"]
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.origin_tags())

    def test_a_check_that_cannot_start_pushes_nothing(self):
        self.prepared()
        self.ci()
        self.env["LIVE_STUB_EXIT"] = "2"
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNothingPushed(r, kept=True)
        self.assertIn("it stopped before a step's verdict (exit 2): "
                      "cannot start: a made-up reason", r.stdout)

    def test_a_check_stopped_by_a_signal_keeps_nothing(self):
        # Ctrl-C reaches the check (and tee) first: an exit above 128 is
        # no verdict; the check's scratch folder was inside the cut's
        # own, so nothing is left behind.
        self.prepared()
        self.ci()
        self.env["LIVE_STUB_EXIT"] = "130"
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNothingPushed(r)
        self.assertIn("the live installer check of v0.2.0 was stopped (exit 130) — "
                      "nothing pushed", r.stdout)
        self.assertNotIn("FAILED", r.stdout)
        self.assertNotIn("network", r.stdout.split("was stopped (exit 130)")[1])
        [tmpdir] = self.logged("tmpdir")
        self.assertTrue(tmpdir.startswith(str(self.d / "taxjson-release-live-v0.2.0.")), tmpdir)
        self.assertTrue(tmpdir.endswith("/tmp"), tmpdir)

    def test_a_cut_stopped_during_the_check_pushes_nothing(self):
        self.prepared()
        self.ci()
        self.env["LIVE_STUB_KILL"] = "1"
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        self.assertIn("the live installer check of v0.2.0 was stopped — "
                      "nothing pushed", r.stdout)

    def test_the_check_gets_the_version_commits_installer(self):
        vc = self.prepared()
        (self.dev / "install.sh").write_text(
            "#!/usr/bin/env bash\necho 'made-up installer, second edition'\n")
        self.git(self.dev, "commit", "-q", "-am", "a later installer")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)
        self.assertEqual((self.d / "live.installer").read_text(),
                         self.git(self.dev, "show", f"{vc}:install.sh") + "\n")
        self.assertIn("first edition", (self.d / "live.installer").read_text())
        args = self.logged("args")
        self.assertNotEqual(args[args.index("--installer") + 1],
                            str(self.dev / "install.sh"))

    def land(self, message):
        self.git(self.dev, "commit", "-q", "-am", message)
        self.git(self.dev, "push", "-q", "origin", "main")

    def stub_with(self, exceptions="", fail=False):
        """The fixture's stand-in, with a FROM_EXCEPTIONS block of these
        lines; `fail`: a check that fails whatever it is given."""
        text = (self.dev / "scripts" / "live_install_check.sh").read_text().split(
            "\nFROM_EXCEPTIONS=", 1)[0]
        if fail:
            text = text.replace("\nset -u\n", '\nset -u\necho "FAIL (a made-up step): the checkout\'s own check ran"\nexit 1\n', 1)
        return f'{text}\nFROM_EXCEPTIONS="\n{exceptions}"\n'

    def test_the_check_is_the_version_commits_own(self):
        """Backlog TJ-5880: the cut runs the check the version commit
        carries, the one the tag's hosted run (live_gate's) runs too, not
        this checkout's, and says when they differ; an exception line the
        checkout has dropped since is no refusal."""
        check = self.dev / "scripts" / "live_install_check.sh"
        check.write_text(self.stub_with("v0.0.9 a made-up defect\n"))
        self.land("an exception")
        vc = self.prepared()
        check.write_text(self.stub_with(fail=True))
        self.land("a later check, which fails")
        self.ci()
        # The version commit's check failing (the network): the cut fails,
        # saying the checkout's other text is not in the release.
        self.env["LIVE_STUB_FAIL"] = "FAIL (a made-up step): the version commit's check"
        r = self.release("v0.2.0")
        self.assertNothingPushed(r, kept=True)
        self.assertIn("(The check was the version commit's, v0.2.0's own; changed in this checkout since: "
                      "scripts/live_install_check.sh, which v0.2.0 does not carry.)", r.stdout)
        for p in self.d.glob("taxjson-release-live-*"):
            shutil.rmtree(p)
        del self.env["LIVE_STUB_FAIL"]
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)
        self.assertIn("PASS: a stand-in", r.stdout)
        self.assertNotIn("the checkout's own check ran", r.stdout)
        self.assertIn(f"Changed in this checkout since the version commit {vc[:9]}: scripts/live_install_check.sh. "
                      f"The check run here is {vc[:9]}'s, the copy v0.2.0 carries and its hosted run uses; a change "
                      "landed after the version commit is in the next version, not in v0.2.0.", r.stdout)
        # Said again once tagged: the first line stands above the check's output.
        again = (f"Changed in this checkout since the version commit {vc[:9]}, and not in v0.2.0: "
                 "scripts/live_install_check.sh (the check that passed was v0.2.0's own).\n")
        self.assertIn(again, r.stdout)
        self.assertLess(r.stdout.index("tagged v0.2.0 on the dev repo"), r.stdout.index(again))
        # (run from the cut's own folder, beside the version commit's installer)
        installer = self.logged("args")[self.logged("args").index("--installer") + 1]
        self.assertEqual(self.logged("script"), [os.path.join(os.path.dirname(installer), "live_install_check.sh")])

    def test_an_exception_landed_after_the_version_commit_refuses_the_cut(self):
        """Backlog TJ-5880: a FROM_EXCEPTIONS line landed after the version
        commit is in neither the cut's run nor the hosted one: refused
        before anything is tagged or asked, naming the line (its white space
        made single, as the check reads it) and the next version. Compared by
        release name: a release the version commit excepts too, its reason
        or spacing changed since, is not named."""
        check = self.dev / "scripts" / "live_install_check.sh"
        check.write_text(self.stub_with("  v0.0.9   an old   defect\n"))
        self.land("an exception before the version commit")
        self.prepared()
        check.write_text(self.stub_with("v0.0.9 an old defect, reworded\n  v0.1.0   a made-up   defect\n"))
        self.land("an exception after the version commit")
        self.ci()
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        self.assertIn("(FROM_EXCEPTIONS):\n    v0.1.0 a made-up defect\nThe cut and", r.stdout)
        self.assertNotIn("    v0.0.9", r.stdout)
        said = " ".join(r.stdout.split())
        self.assertIn("this checkout's scripts/live_install_check.sh excepts what the version commit", said)
        self.assertIn("(FROM_EXCEPTIONS): v0.1.0 a made-up defect The cut and the public repo's run of v0.2.0 "
                      "both run the check v0.2.0 carries, the version commit's, so a line landed after it is in "
                      "neither — nothing tagged. A line for this release goes in before its version commit: "
                      "prepare and cut the next patch version, which carries it: scripts/release.sh v0.2.1 "
                      "--prepare; v0.2.0 is never released.", said)
        self.assertNotIn("== the installer of v0.2.0", r.stdout)
        self.assertFalse(self.ci_paths(), "refused before GitHub CI is asked")

    def test_a_reworded_reason_is_said_not_refused(self):
        """The review of 2026-12-10: a reason reworded since the version
        commit (the same release excepted) refused the cut, nothing tagged.
        Compared by release name, it is one more difference, said before the
        check and again once tagged."""
        check = self.dev / "scripts" / "live_install_check.sh"
        check.write_text(self.stub_with("v0.1.0 its installer cannot build later releases\n"))
        self.land("an exception, before the version commit")
        vc = self.prepared()
        check.write_text(self.stub_with("v0.1.0 its installer cannot build a later release (a made-up id)\n"))
        self.land("the same exception, its reason reworded")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)
        self.assertNotIn("excepts what the version commit", r.stdout)
        self.assertIn(f"Changed in this checkout since the version commit {vc[:9]}: scripts/live_install_check.sh.",
                      r.stdout)

    def test_a_changed_workflow_is_said(self):
        """The workflow the tag's hosted run uses, changed after the version
        commit, is said as the check is (its run is the tag's)."""
        wf = self.dev / ".github" / "workflows" / "live-install.yml"
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text("# a made-up workflow, first edition\n")
        self.git(self.dev, "add", "-A")
        self.land("a workflow")
        vc = self.prepared()
        wf.write_text("# a made-up workflow, second edition\n")
        self.land("the workflow changed after the version commit")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"Changed in this checkout since the version commit {vc[:9]}: "
                      ".github/workflows/live-install.yml. The check run here", r.stdout)
        self.assertIn(f"Changed in this checkout since the version commit {vc[:9]}, and not in v0.2.0: "
                      ".github/workflows/live-install.yml (the check that passed", r.stdout)

    def test_an_exception_after_a_reason_ending_in_a_quote_is_read(self):
        """The review of 2026-12-10: the block was taken to end at any line
        ending in a quote, so a reason ending in an escaped one hid every
        line after it (the cut tagged). It ends at a lone quote, as the
        check writes it."""
        check = self.dev / "scripts" / "live_install_check.sh"
        first = 'v0.0.9 fails in \\"tjs upgrade\\"\n'
        check.write_text(self.stub_with(first))
        self.land("an exception whose reason ends in a quote")
        self.prepared()
        check.write_text(self.stub_with(first + "v0.1.0 a line landed after the version commit\n"))
        self.land("a second exception, after the version commit")
        self.ci()
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        self.assertIn("(FROM_EXCEPTIONS):\n    v0.1.0 a line landed after the version commit\n", r.stdout)

    def test_a_version_commit_without_the_check_tags_nothing(self):
        check = self.dev / "scripts" / "live_install_check.sh"
        text = check.read_text()
        check.unlink()
        self.land("no live check")
        vc = self.prepared()
        check.write_text(text)
        check.chmod(0o755)
        self.git(self.dev, "add", "scripts/live_install_check.sh")
        self.land("the live check back")
        self.ci()
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        self.assertIn(f"the version commit {vc[:9]} of v0.2.0 has no scripts/live_install_check.sh — the cut "
                      "runs the check the tag carries, the one its hosted run uses; nothing tagged", r.stdout)

    def test_without_the_check_nothing_is_tagged(self):
        self.prepared()
        self.ci()
        (self.dev / "scripts" / "live_install_check.sh").unlink()
        self.git(self.dev, "commit", "-q", "-am", "no live check")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("scripts/live_install_check.sh is missing from this "
                      "checkout", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertFalse(self.ci_paths(), "refused before asking CI")

    def test_a_version_commit_without_an_installer_is_not_tagged(self):
        (self.dev / "install.sh").unlink()
        self.git(self.dev, "commit", "-q", "-am", "no installer")
        self.git(self.dev, "push", "-q", "origin", "main")
        vc = self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"the version commit {vc[:9]} of v0.2.0 has no install.sh",
                      r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.assertFalse(self.ci_paths(), "refused before asking CI")

    def test_no_switch_skips_it(self):
        # Between the tag's pre-push gate and its push, unconditional.
        text = (REPO / "scripts" / "release.sh").read_text()
        gate = text.index("scripts/hooks/pre-push origin")
        check = text.index("\nlive_check\n")
        self.assertLess(gate, check)
        self.assertLess(check, text.index('git push --quiet origin "refs/tags/$TAG"'))
        body = text[text.index("live_check() {"):check]
        self.assertNotIn("SKIP", body.upper())
        # The trap is set before anything can fail: a temporary folder
        # that cannot be made deletes the tag too.
        self.assertLess(body.index("' EXIT"), body.index("mktemp -d"))


class TestTagGuard(_Sandbox):
    """scripts/hooks/pre-push refuses any pushed tag that is not an
    annotated vX.Y.Z on main, and every tag delete or move."""

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.origin))
        self.repo = self.d / "repo"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.repo))
        self.git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
        (self.repo / "scripts" / "hooks").mkdir(parents=True)
        shutil.copy(REPO / "scripts" / "check-pii.sh",
                    self.repo / "scripts")
        shutil.copy(REPO / "scripts" / "hooks" / "pre-push",
                    self.repo / "scripts" / "hooks")
        (self.repo / ".gitignore").write_text("scripts/\n")
        self.commit("a")
        self.git(self.repo, "push", "-q", "origin", "main")
        self.a = self.git(self.repo, "rev-parse", "HEAD")

    def commit(self, name):
        (self.repo / f"{name}.txt").write_text(f"{name}\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", name)
        return self.git(self.repo, "rev-parse", "HEAD")

    def hook(self, lines):
        return subprocess.run(
            ["bash", str(self.repo / "scripts" / "hooks" / "pre-push"),
             "origin", str(self.origin)], cwd=self.repo, capture_output=True,
            text=True, input=lines, env=self.env)

    def tag_line(self, name, remote_sha=_Z):
        sha = self.git(self.repo, "rev-parse", f"refs/tags/{name}")
        return f"refs/tags/{name} {sha} refs/tags/{name} {remote_sha}\n"

    def assertRefused(self, r, why):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("refusing to push these tags", r.stderr)
        self.assertIn(why, r.stderr)
        self.assertIn("never `git push --tags`", r.stderr)

    def test_annotated_release_on_main_passes(self):
        self.git(self.repo, "tag", "-a", "v1.2.3", "-m", "taxjson v1.2.3")
        r = self.hook(self.tag_line("v1.2.3"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_annotated_fast_lane_tag_on_main_passes(self):
        self.git(self.repo, "tag", "-a", "channels-20261014T120000Z",
                 "-m", "tjs channels: stable → v1.2.3")
        r = self.hook(self.tag_line("channels-20261014T120000Z"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_bad_names_and_lightweight_tags(self):
        for name in ("release-1", "v1.2", "v1.2.3-rc1", "v01.2.3x",
                     "channels-2026", "channels-20261014T120000"):
            self.git(self.repo, "tag", "-a", name, "-m", "t")
            self.assertRefused(self.hook(self.tag_line(name)),
                               f"{name}: not a release tag (vX.Y.Z)")
        self.git(self.repo, "tag", "v1.2.4")
        self.assertRefused(self.hook(self.tag_line("v1.2.4")),
                           "v1.2.4: a lightweight tag")

    def test_commit_must_be_on_main(self):
        self.git(self.repo, "checkout", "-q", "-b", "side")
        self.commit("side")
        self.git(self.repo, "tag", "-a", "v1.2.5", "-m", "t")
        self.git(self.repo, "checkout", "-q", "main")
        self.assertRefused(self.hook(self.tag_line("v1.2.5")),
                           "v1.2.5: its commit is not on origin's main")
        # A new main commit is fine when the same push sends that main.
        c = self.commit("c")
        self.git(self.repo, "tag", "-a", "v1.2.6", "-m", "t")
        self.assertRefused(self.hook(self.tag_line("v1.2.6")),
                           "not on origin's main")
        main = f"refs/heads/main {c} refs/heads/main {self.a}\n"
        r = self.hook(main + self.tag_line("v1.2.6"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # ...but not a main pushed to another branch name.
        other = f"refs/heads/main {c} refs/heads/wip {_Z}\n"
        self.assertRefused(self.hook(other + self.tag_line("v1.2.6")),
                           "not on origin's main")

    def test_delete_and_move_refused(self):
        self.git(self.repo, "tag", "-a", "v1.2.3", "-m", "t")
        sha = self.git(self.repo, "rev-parse", "v1.2.3")
        r = self.hook(f"(delete) {_Z} refs/tags/v1.2.3 {sha}\n")
        self.assertRefused(r, "v1.2.3: deleting a release tag — cancel a release with "
                              "scripts/release.sh v1.2.3 --cancel")
        self.env["TAXJSON_RELEASE_CANCEL"] = "v1.2.3"
        r = self.hook(f"(delete) {_Z} refs/tags/v1.2.3 {sha}\n")
        self.assertRefused(r, "v1.2.3: deleting a tag")
        self.assertIn("with no remote 'public' this one cannot be told unpublished", r.stderr)
        r = self.hook(self.tag_line("v1.2.3", remote_sha=self.a))
        self.assertRefused(r, "v1.2.3: moving a tag")

    def _public(self):
        """The public repo (bare), the remote `public` at publish.toml's
        address reaching it; v1.2.3 published, v1.2.4 and a fast-lane tag
        not."""
        public = self.d / "public.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(public))
        public_remote(self.git, self.repo, public)
        for name in ("v1.2.3", "v1.2.4", "channels-20261014T120000Z"):
            self.git(self.repo, "tag", "-a", name, "-m", "t")
        self.git(self.repo, "push", "-q", str(public), "v1.2.3")       # published
        return public

    def delete(self, name, remote="origin", **env):
        """The hook on a delete of tag NAME, as scripts/release.sh --cancel
        pushes it (TAXJSON_RELEASE_CANCEL names it)."""
        sha = self.git(self.repo, "rev-parse", name)
        return subprocess.run(
            ["bash", str(self.repo / "scripts" / "hooks" / "pre-push"), remote,
             str(self.origin)], cwd=self.repo, capture_output=True, text=True,
            input=f"(delete) {_Z} refs/tags/{name} {sha}\n",
            env={**self.env, "TAXJSON_RELEASE_CANCEL": name, **env})

    def reach(self, url, bare):
        """The remote `public` at `url`, which reaches the bare repository
        `bare` (the address's one url.<base>.insteadOf)."""
        self.git(self.repo, "remote", "set-url", "public", url)
        for line in self.git(self.repo, "config", "--get-regexp", r"^url\..*\.insteadof$",
                             ok=False).splitlines():
            self.git(self.repo, "config", "--unset-all", line.split()[0])
        self.git(self.repo, "config", f"url.{bare}.insteadOf", url)

    def test_only_a_release_tag_the_public_repo_lacks_is_deleted(self):
        """Backlog TJ-5666: deleting a release tag the publisher has not
        published cancels that release; a published one is never deleted,
        nor one whose public repo cannot be read, nor a fast-lane tag."""
        self._public()
        delete = self.delete
        r = delete("v1.2.4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # By hand (no release.sh --cancel), it would leave no record.
        self.assertRefused(delete("v1.2.4", TAXJSON_RELEASE_CANCEL=""),
                           "v1.2.4: deleting a release tag — cancel a release with "
                           "scripts/release.sh v1.2.4 --cancel")
        self.assertRefused(delete("v1.2.4", TAXJSON_RELEASE_CANCEL="v1.2.3"),
                           "v1.2.4: deleting a release tag")
        self.assertRefused(delete("v1.2.3"), "v1.2.3: deleting a tag — a published release is "
                                             "never deleted")
        self.assertRefused(delete("channels-20261014T120000Z"),
                           "channels-20261014T120000Z: deleting a tag — only a release tag the "
                           "public repo does not have is deleted")
        self.assertRefused(delete("v1.2.4", remote="public"), "v1.2.4: deleting a tag on the "
                                                              "public repo")
        # Only the remote `public` is read: no setting points the check at
        # another repo (an empty one, here, which has neither tag).
        empty = self.d / "empty.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(empty))
        self.git(self.repo, "remote", "add", "mirror", str(empty))
        self.assertRefused(delete("v1.2.3", TAXJSON_PUBLIC_REMOTE="mirror"),
                           "v1.2.3: deleting a tag — a published release is never deleted")
        # A `public` at publish.toml's address that lists no release tag is
        # not the public repo; one that cannot be read tells nothing.
        self.reach(PUBLIC_URL, empty)
        self.assertRefused(delete("v1.2.4"), "v1.2.4: deleting a tag — the remote 'public' lists "
                                             "no release tag, so it is not the public repo")
        self.reach(PUBLIC_URL, self.d / "gone.git")
        self.assertRefused(delete("v1.2.4"), "v1.2.4: deleting a tag — the public repo's tags "
                                             "could not be read")

    def test_the_remote_public_must_be_the_public_repository_publish_toml_names(self):
        """Backlog TJ-5731: two mistakes at once — TAXJSON_RELEASE_CANCEL set
        by hand, and `public` pointed at another repository with release
        tags (an old mirror of the public repo, its tags before v1.2.3) — let
        a published release's dev tag be deleted. The remote's address must
        be the public repository publish.toml names."""
        public = self._public()
        mirror = self.d / "old-mirror.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(mirror))
        self.git(self.repo, "tag", "-a", "v1.2.2", "-m", "t")
        self.git(self.repo, "push", "-q", str(mirror), "v1.2.2")
        self.git(self.repo, "remote", "set-url", "public", str(mirror))
        r = self.delete("v1.2.3")
        self.assertRefused(r, "v1.2.3: deleting a tag — the remote 'public' is not the public "
                              "repository publish.toml names (github.com/taxjson/taxjson), so this "
                              "one cannot be told unpublished")
        self.assertNotIn(str(mirror), r.stderr, "an address is not said: it may hold a token")
        # publish.toml's address in the forms git takes, any case: read.
        for url in ("https://github.com/taxjson/taxjson", "https://github.com/TaxJSON/taxjson.git/",
                    "git@github.com:taxjson/taxjson.git", "ssh://git@github.com/taxjson/taxjson.git"):  # pii-ok: git's SSH user, not a mailbox
            with self.subTest(url=url):
                self.reach(url, public)
                self.assertRefused(self.delete("v1.2.3"), "v1.2.3: deleting a tag — a published "
                                                          "release is never deleted")
                r = self.delete("v1.2.4")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Another address, even one that reaches the public repo, is not it.
        for url in ("https://github.com/taxjson/taxjson-old.git", "https://gitlab.com/taxjson/taxjson.git",
                    "https://git@github.com/taxjson/taxjson.git", str(public)):  # pii-ok: git's SSH user, not a mailbox
            with self.subTest(url=url):
                self.reach(url, public)
                self.assertRefused(self.delete("v1.2.4"), "v1.2.4: deleting a tag — the remote "
                                                          "'public' is not the public repository")
        # A second address of the remote counts too.
        self.reach(PUBLIC_URL, public)
        self.git(self.repo, "remote", "set-url", "--add", "public", str(mirror))
        self.assertRefused(self.delete("v1.2.4"), "the remote 'public' is not the public repository")
        self.git(self.repo, "remote", "set-url", "--delete", "public", str(mirror))
        self.assertEqual(self.delete("v1.2.4").returncode, 0)
        # publish.toml naming another repository, or none.
        (self.repo / "publish.toml").write_text('public = "someone/taxjson"\n')
        self.assertRefused(self.delete("v1.2.4"), "the remote 'public' is not the public repository "
                                                  "publish.toml names (github.com/someone/taxjson)")
        (self.repo / "publish.toml").unlink()
        self.assertRefused(self.delete("v1.2.4"), "v1.2.4: deleting a tag — publish.toml names no "
                                                  "public repository")

    def test_a_real_push_of_every_tag_is_refused(self):
        self.git(self.repo, "config", "core.hooksPath",
                 str(self.repo / "scripts" / "hooks"))
        self.git(self.repo, "tag", "-a", "v1.2.3", "-m", "taxjson v1.2.3")
        self.git(self.repo, "tag", "old-private-tag")
        r = subprocess.run(["git", "push", "-q", "origin", "--tags"],
                           cwd=self.repo, capture_output=True, text=True,
                           env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("old-private-tag: not a release tag", r.stderr)
        self.assertEqual(self.git(self.repo, "ls-remote", "--tags", "origin"),
                         "")
        r = subprocess.run(["git", "push", "-q", "origin", "v1.2.3"],
                           cwd=self.repo, capture_output=True, text=True,
                           env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("refs/tags/v1.2.3",
                      self.git(self.repo, "ls-remote", "--tags", "origin"))


class _PromoteRepo(_Sandbox):
    """A bare origin with annotated v0.1.0..v0.3.0 on main and
    channels.json (stable v0.2.0, beta v0.3.0), and a clone holding
    scripts/promote.sh (and the scripts it runs and sources). Each release
    carries a live-install.yml that runs its own installer (LIVE_WORKFLOW)."""

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.origin))
        self.dev = self.d / "dev"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.dev))
        self.git(self.dev, "symbolic-ref", "HEAD", "refs/heads/main")
        (self.dev / "scripts" / "hooks").mkdir(parents=True)
        for f in ("promote.sh", "check-public.sh", "check-pii.sh",
                  "hooks/pre-push", "hooks/land", "github-ci.sh", "release-versions.sh"):
            shutil.copy(REPO / "scripts" / f, self.dev / "scripts" / f)
        shutil.copy(REPO / "house.toml", self.dev / "house.toml")
        wf = self.dev / ".github" / "workflows" / "live-install.yml"
        wf.parent.mkdir(parents=True)
        wf.write_text(LIVE_WORKFLOW)
        for i, tag in enumerate(("v0.1.0", "v0.2.0", "v0.3.0")):
            (self.dev / "f.txt").write_text(f"{i}\n")
            self.git(self.dev, "add", "-A")
            self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
            self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        (self.dev / "channels.json").write_text(
            json.dumps({"stable": "v0.2.0", "beta": "v0.3.0"}, indent=2)
            + "\n")
        self.git(self.dev, "add", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "channels")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.1.0",
                 "v0.2.0", "v0.3.0")
        # The public repo, as the publisher left it: the same releases.
        self.public = self.d / "public.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.public))
        self.git(self.dev, "push", "-q", str(self.public), "main", "v0.1.0",
                 "v0.2.0", "v0.3.0")
        self.git(self.dev, "remote", "add", "public", str(self.public))
        self.git(self.dev, "remote", "set-url", "--push", "public",
                 "DISABLED")
        self.api({})

    def api(self, table, public=None, live=None):
        """The stub's API answers: `table`, the public repo's live-install.yml
        run (`live`, a live_api() table; default: passed on both machines),
        then what GitHub serves beside the code (empty unless `public` says
        otherwise)."""
        f = self.d / "api.json"
        f.write_text(json.dumps(dict(table, **(live_api() if live is None else live),
                                     **_public_api(**(public or {})))))
        self.env["GH_STUB_API"] = str(f)

    @staticmethod
    def runs(*runs, then=None):
        table = {"actions/workflows/tests.yml/runs": {"workflow_runs": [
            {"id": 4242, "status": st, "conclusion": co} for st, co in runs]}}
        if then:
            table["actions/runs/4242"] = {"status": then[0], "conclusion": then[1]}
        return table

    def promote(self, *args, stdin="", path=None, **env):
        e = dict(self.env, **env)
        if path:
            e["PATH"] = path
        return subprocess.run(
            ["bash", str(self.dev / "scripts" / "promote.sh"), *args],
            cwd=self.d, capture_output=True, text=True, input=stdin, env=e)

    def head(self):
        return self.git(self.dev, "rev-parse", "HEAD")

    def origin_channels(self):
        self.git(self.dev, "fetch", "-q", "origin")
        return json.loads(self.git(self.dev, "show",
                                   "origin/main:channels.json"))

    def api_paths(self):
        return [c[1] for c in self.gh_calls() if c[0] == "api"]

    def assertRefused(self, r, needle, head=None):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stderr)
        if head is not None:
            self.assertEqual(self.head(), head, "a refusal commits nothing")
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.2.0", "beta": "v0.3.0"})


class TestPromoteGates(_PromoteRepo):
    def test_without_the_tripwires_read_nothing_is_promoted(self):
        """promote.sh sources the tripwire's read (kit_evidence,
        TRIPWIRE_AFTER) from scripts/release-versions.sh (backlog TJ-5884):
        a checkout without it is refused before anything is read."""
        h = self.head()
        (self.dev / "scripts" / "release-versions.sh").unlink()
        r = self.promote("v0.3.0")
        self.assertRefused(r, "✗ scripts/release-versions.sh is missing from this checkout (the tripwire's "
                              "read of the public releases, kit_evidence) — nothing is promoted.", h)
        self.assertEqual(self.gh_calls(), [])

    def test_forward_needs_green_ci_on_the_tags_commit(self):
        self.api(self.runs(("completed", "success")))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CI passed on v0.3.0", r.stdout)
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0")
        sha = self.git(self.dev, "rev-parse", "v0.3.0^{commit}")
        runs = [x for x in self.api_paths() if "actions/workflows" in x]
        self.assertEqual(runs, [
            f"repos/taxjson/taxjson/actions/workflows/tests.yml/runs"
            f"?head_sha={sha}&event=push&branch=main&per_page=1",
            # (the site's line first, said before the gate's own verdict)
            f"repos/taxjson/taxjson/actions/workflows/live-install-site.yml/runs"
            f"?head_sha={sha}&event=push&branch=v0.3.0&per_page=1",
            f"repos/taxjson/taxjson/actions/workflows/live-install.yml/runs"
            f"?head_sha={sha}&event=push&branch=v0.3.0&per_page=1"])

    def test_red_missing_or_failed_ci_refuses(self):
        h = self.head()
        self.api(self.runs(("completed", "failure")))
        self.assertRefused(self.promote("v0.3.0"),
                           "CI failed on v0.3.0 (failure): https://github.com/"
                           "taxjson/taxjson/actions/runs/4242", h)
        self.api(self.runs())
        self.assertRefused(self.promote("v0.3.0"), "No tests.yml run for "
                           "v0.3.0", h)
        self.api({"actions/workflows": {"__fail__": 1}})
        self.assertRefused(self.promote("v0.3.0"),
                           "Could not ask GitHub about CI", h)
        self.api(self.runs(("in_progress", None), then=("completed", "failure")))
        r = self.promote("v0.3.0")
        self.assertIn("still running", r.stdout)
        self.assertRefused(r, "CI failed on v0.3.0 (failure)", h)
        self.assertRefused(self.promote("v0.3.0", path=self.path_without("gh")),
                           "the gh command is not installed", h)

    def test_running_ci_is_waited_for(self):
        self.api(self.runs(("in_progress", None), then=("completed", "success")))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("still running", r.stdout)
        self.assertTrue(any(c[0] == "api" and "repos/taxjson/taxjson/actions/runs/4242" in c
                            for c in self.gh_calls()), self.gh_calls())

    def test_ignore_ci_warns_and_backwards_is_not_held_to_ci(self):
        r = self.promote("v0.3.0", TAXJSON_PROMOTE_IGNORE_CI="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WARNING: GitHub Actions CI NOT checked", r.stderr)
        self.assertFalse([x for x in self.api_paths()
                          if "actions/workflows/tests.yml" in x])
        # (the live install is no CI run: the switch leaves it asked)
        self.assertTrue([x for x in self.api_paths()
                         if "actions/workflows/live-install.yml" in x])
        self.gh_log.unlink()
        # (beta, v0.3.0 already, stays: it is not older than stable.)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.3.0", "beta": "v0.3.0"})
        # A rollback: stable back to v0.1.0 (beta never goes below stable,
        # so a beta rollback stops at stable's release).
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.1.0", "beta": "v0.3.0"})
        self.assertFalse([x for x in self.api_paths()
                          if "actions/workflows" in x])

    def test_local_main_must_be_origin_main(self):
        self.api(self.runs(("completed", "success")))
        (self.dev / "wip.txt").write_text("work in progress\n")
        self.git(self.dev, "add", "wip.txt")
        self.git(self.dev, "commit", "-q", "-m", "wip")
        h = self.head()
        self.assertRefused(self.promote("v0.3.0"),
                           "Local main is not origin/main (1 commit(s) ahead, "
                           "0 behind)", h)
        self.git(self.dev, "push", "-q", "origin", "main")
        self.git(self.dev, "reset", "-q", "--hard", "HEAD~1")
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("(0 commit(s) ahead, 1 behind)", r.stderr)

    def test_tag_must_be_annotated_on_origin_main(self):
        self.api(self.runs(("completed", "success")))
        h = self.head()
        self.git(self.dev, "tag", "v0.4.0")                 # lightweight
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        self.assertRefused(self.promote("v0.4.0"), "v0.4.0 is a lightweight "
                           "tag", h)
        self.git(self.dev, "tag", "-a", "v0.5.0", "-m", "t")  # local only
        self.assertRefused(self.promote("v0.5.0"), "v0.5.0 is not on origin",
                           h)
        self.git(self.dev, "checkout", "-q", "-b", "side")
        (self.dev / "side.txt").write_text("side\n")
        self.git(self.dev, "add", "side.txt")
        self.git(self.dev, "commit", "-q", "-m", "side")
        self.git(self.dev, "tag", "-a", "v0.6.0", "-m", "t")
        self.git(self.dev, "push", "-q", "origin", "v0.6.0")
        self.git(self.dev, "checkout", "-q", "main")
        self.assertRefused(self.promote("v0.6.0"), "v0.6.0 is not on "
                           "origin/main", h)

    def test_refused_push_takes_the_promote_commit_back(self):
        self.api(self.runs(("completed", "success")))
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'main moved on' >&2\nexit 1\n")
        hook.chmod(0o755)
        (self.dev / "f.txt").write_text("staged, not promoted\n")
        self.git(self.dev, "add", "f.txt")
        h = self.head()
        r = self.promote("v0.3.0")
        self.assertRefused(r, "the promote commit is taken back", h)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"),
                         "M  f.txt", "other work is left alone")
        self.assertEqual(json.loads((self.dev / "channels.json").read_text()),
                         {"stable": "v0.2.0", "beta": "v0.3.0"})

    def test_missing_pre_push_gate_refuses_before_anything(self):
        # A checkout without the hook (or its scanner) used to skip the
        # PII gate silently and push.
        self.api(self.runs(("completed", "success")))
        h = self.head()
        for f in ("hooks/pre-push", "check-pii.sh"):
            with self.subTest(missing=f):
                p = self.dev / "scripts" / f
                saved = p.read_bytes()
                p.unlink()
                self.assertRefused(self.promote("v0.3.0"),
                                   f"scripts/{f} is missing", h)
                self.assertFalse(self.api_paths(), "refused before any check")
                p.write_bytes(saved)

    def test_pre_push_gate_runs_without_its_executable_bit(self):
        self.api(self.runs(("completed", "success")))
        hook = self.dev / "scripts" / "hooks" / "pre-push"
        hook.write_text("echo 'stub gate ran' >&2\nexit 1\n")
        hook.chmod(0o644)
        h = self.head()
        r = self.promote("v0.3.0")
        self.assertRefused(r, "pre-push gate refused", h)
        self.assertIn("stub gate ran", r.stderr)


class TestPromoteNeedsTheLiveInstall(_PromoteRepo):
    """Backlog TJ-5831 (the owner's ruling of 2026-12-08: required): a
    forward move waits for the public repo's live-install.yml run for the
    publisher's push of the tag, on the commit the public tag names, and
    moves only once both its jobs, Linux and macOS, have passed. No switch
    skips it; a rollback is not held to it."""

    URL = "https://github.com/taxjson/taxjson/actions/runs/4343"
    SITE_URL = "https://github.com/taxjson/taxjson/actions/runs/4545"
    SITE = ("The site's line (live-install-site.yml: the website's wrapper, which runs the "
            "installer of the release stable names; read, not a gate)")

    def setUp(self):
        super().setUp()
        self.ci = self.runs(("completed", "success"))
        self.api(self.ci)

    def live(self, *runs, **kw):
        self.api(self.ci, live=live_api(*runs, **kw))

    def test_both_machines_passed_on_the_public_tags_commit(self):
        # The publisher's release commit: the public tag names another
        # commit than the dev tag (the same tree), and the run is that one's.
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        base = self.git(self.dev, "rev-parse", "FETCH_HEAD")
        pub = self.git(self.dev, "commit-tree", "v0.3.0^{tree}", "-p", base, "-m", "Release v0.3.0")
        self.git(self.dev, "push", "-q", str(self.public), f"{pub}:refs/heads/main")
        self.git(self.public, "tag", "-f", "-a", "v0.3.0", pub, "-m", "taxjson v0.3.0")
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"✓ live-install.yml passed on v0.3.0 (live-install.yml, {self.URL})", r.stdout)
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0")
        live = [x for x in self.api_paths() if "live-install.yml" in x or "4343" in x]
        self.assertEqual(live, [
            f"repos/taxjson/taxjson/actions/workflows/live-install.yml/runs"
            f"?head_sha={pub}&event=push&branch=v0.3.0&per_page=1",
            "repos/taxjson/taxjson/actions/runs/4343/jobs?filter=latest&per_page=100"])
        # The site's line of the same push, said on a line of its own.
        site = [x for x in self.api_paths() if "live-install-site.yml" in x or "4545" in x]
        self.assertEqual(site, [
            f"repos/taxjson/taxjson/actions/workflows/live-install-site.yml/runs"
            f"?head_sha={pub}&event=push&branch=v0.3.0&per_page=1",
            "repos/taxjson/taxjson/actions/runs/4545/jobs?filter=latest&per_page=100"])
        self.assertIn(f"✓ {self.SITE} passed on v0.3.0: {self.SITE_URL}\n", r.stdout)

    def test_a_failed_or_cancelled_run_refuses(self):
        h = self.head()
        for conclusion in ("failure", "cancelled"):
            with self.subTest(conclusion=conclusion):
                self.live(("completed", conclusion))
                r = self.promote("v0.3.0")
                self.assertRefused(r, f"live-install.yml failed on v0.3.0 ({conclusion}): {self.URL}", h)
                self.assertIn("The live install of v0.3.0 on the public repo has not passed on Linux "
                              "and macOS (above) — nothing changed.", r.stderr)
                # The site's line is said on a refusal too, never only on a pass (the
                # review of 2026-12-09).
                self.assertIn(f"✓ {self.SITE} passed on v0.3.0: {self.SITE_URL}\n", r.stdout)

    def test_a_run_still_going_is_waited_for_then_judged(self):
        h = self.head()
        self.live(("queued", None), then=("completed", "failure"))
        r = self.promote("v0.3.0")
        self.assertIn("live-install.yml for v0.3.0 is still running — waiting for it", r.stdout)
        self.assertRefused(r, f"live-install.yml failed on v0.3.0 (failure): {self.URL}", h)
        self.live(("in_progress", None), then=("completed", "success"))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"live-install.yml for v0.3.0 is still running — waiting for it, up to 135 min: "
                      f"{self.URL}", r.stdout)
        self.assertIn("repos/taxjson/taxjson/actions/runs/4343", self.api_paths())
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0")

    def test_no_run_yet_refuses(self):
        h = self.head()
        self.api(self.ci, live={"actions/workflows/live-install.yml/runs": {"workflow_runs": []}})
        r = self.promote("v0.3.0")
        self.assertRefused(r, "No live-install run for v0.3.0 yet: the publisher's push of the tag "
                              "starts it (https://github.com/taxjson/taxjson/actions/workflows/"
                              "live-install.yml).", h)
        self.assertIn("No live-install.yml run for v0.3.0", r.stderr)

    def test_a_skipped_or_missing_job_is_no_pass(self):
        h = self.head()
        mac = "macos-15 / the release's own installer"
        linux = "ubuntu-24.04 / the release's own installer"
        for jobs, said in (
                ((("success", linux), ("skipped", mac)),
                 f"did not pass on every job (a skipped job is no pass): {mac} (skipped)"),
                ((("success", linux), ("failure", mac)), f"{mac} (failure)"),
                ((("success", linux),), "has no job macos-… that passed"),
                ((), "has no job ubuntu-… that passed")):
            with self.subTest(jobs=jobs):
                self.live(jobs=jobs)
                self.assertRefused(self.promote("v0.3.0"), said, h)

    def test_no_gh_or_no_answer_refuses_and_no_switch_skips_it(self):
        h = self.head()
        ignore = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        r = self.promote("v0.3.0", path=self.path_without("gh"), **ignore)
        self.assertRefused(r, "Can't check live-install.yml: the gh command is not installed.", h)
        self.assertIn("has not passed on Linux and macOS", r.stderr)
        self.api(self.ci, live={"actions/workflows/live-install.yml/runs": {"__fail__": 1}})
        self.assertRefused(self.promote("v0.3.0", **ignore),
                           "Could not ask GitHub about live-install.yml for v0.3.0", h)
        self.api(self.ci, live=dict(live_api(), **{"actions/runs/4343/jobs": {"__fail__": 1}}))
        self.assertRefused(self.promote("v0.3.0"), "Could not ask GitHub about the jobs of "
                           f"live-install.yml's run on v0.3.0: {self.URL}", h)
        self.live(("completed", "failure"))
        self.assertRefused(self.promote("v0.3.0", **ignore), "live-install.yml failed on v0.3.0", h)

    def test_a_fast_lane_tag_that_moves_a_channel_forward_is_held_to_it(self):
        """main's channels.json can name a release no promote checked (a
        promote landed before this check existed, a hand edit landed by
        house land). Run then, promote.sh makes no commit, only the
        fast-lane tag, which moves the public channel to a release neither
        public channel serves: it asks the same checks first, and makes no
        tag while one refuses."""
        (self.dev / "f.txt").write_text("v0.4.0\n")
        self.git(self.dev, "commit", "-q", "-am", "release v0.4.0")
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.4.0")
        self.git(self.dev, "push", "-q", str(self.public), "v0.4.0")
        self.live(("completed", "failure"))
        self.assertEqual(self.promote("v0.4.0").returncode, 1)
        (self.dev / "channels.json").write_text(
            json.dumps({"stable": "v0.4.0", "beta": "v0.4.0"}, indent=2) + "\n")
        self.git(self.dev, "commit", "-q", "-am", "Promote v0.4.0 to stable and beta")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.gh_log.unlink(missing_ok=True)
        r = self.promote("v0.4.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("stable already points at v0.4.0 on main.", r.stdout)
        self.assertIn("The fast-lane tag moves stable forward to v0.4.0 on the public repo (stable: v0.2.0 "
                      "there): the checks of a forward promote first.", r.stdout)
        self.assertIn("The fast-lane tag would move stable forward to v0.4.0 on the public repo, and "
                      "v0.4.0 has not passed the checks above — nothing changed. To go on: run this "
                      "again once v0.4.0 has passed them.", " ".join(r.stderr.split()))
        self.assertEqual(self.git(self.dev, "ls-remote", "origin", "refs/tags/channels-*"), "")
        self.assertTrue([x for x in self.api_paths() if "live-install" in x])
        # Passed: the tag is made, and each check asked once (beta's move to
        # the same release asks nothing more).
        self.live()
        self.gh_log.unlink(missing_ok=True)
        r = self.promote("v0.4.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(self.git(self.dev, "ls-remote", "origin", "refs/tags/channels-*"),
                         r"refs/tags/channels-\d{8}T\d{6}Z")
        self.assertEqual(len([x for x in self.api_paths() if "live-install.yml/runs" in x]), 1)
        self.assertEqual(len([x for x in self.api_paths() if "tests.yml/runs" in x]), 1)

    def test_stable_moved_to_betas_release_by_a_hand_landing_is_held(self):
        """The first review's case: stable → v0.3.0 refused (its live install
        failed), then landed on main by hand. The public repo serves v0.3.0
        on beta, but the fast-lane tag would give it to stable's users: it is
        held as any forward move, and refused, no tag made."""
        self.live(("completed", "failure"))
        self.assertEqual(self.promote("v0.3.0").returncode, 1)
        self.assertEqual(self.lane(), [])
        self.channels_on("origin", stable="v0.3.0", beta="v0.3.0")
        self.gh_log.unlink(missing_ok=True)
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("stable already points at v0.3.0 on main.", r.stdout)
        self.assertIn("The fast-lane tag moves stable forward to v0.3.0 on the public repo (stable: v0.2.0 "
                      "there): the checks of a forward promote first.", r.stdout)
        self.assertIn("The fast-lane tag would move stable forward to v0.3.0 on the public repo, and "
                      "v0.3.0 has not passed the checks above — nothing changed.", " ".join(r.stderr.split()))
        self.assertEqual(self.lane(), [])
        self.assertTrue([x for x in self.asked() if "live-install.yml/runs" in x])

    def test_beta_put_back_to_stables_release_is_not_held(self):
        """The public repo serves v0.3.0 on stable and v0.2.0 on beta (a
        release's publish put beta back); main names v0.3.0 for both. The
        fast-lane tag only gives beta what stable's users run: nothing is
        asked, though v0.3.0's live install failed."""
        self.channels_on(str(self.public), stable="v0.3.0", beta="v0.2.0")
        self.channels_on("origin", stable="v0.3.0", beta="v0.3.0")
        self.live(("completed", "failure"))
        r = self.promote("v0.3.0", "beta")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("beta already points at v0.3.0 on main.", r.stdout)
        self.assertEqual(len(self.lane()), 1)
        self.assertEqual(self.asked(), [])

    def test_a_forward_promote_asks_each_check_once(self):
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("The fast-lane tag moves", r.stdout)
        self.assertEqual(len([x for x in self.api_paths() if "live-install.yml/runs" in x]), 1)
        self.assertEqual(len([x for x in self.api_paths() if "tests.yml/runs" in x]), 1)

    def lane(self):
        return [ln.split("refs/tags/")[1] for ln in
                self.git(self.dev, "ls-remote", "origin", "refs/tags/channels-*").splitlines()
                if not ln.endswith("^{}")]

    def channels_on(self, *where, **chans):
        """channels.json as `chans`, landed by hand on main of each of
        `where` (origin, or the public repo's path)."""
        (self.dev / "channels.json").write_text(json.dumps(chans, indent=2) + "\n")
        self.git(self.dev, "commit", "-q", "-am", f"channels by hand: {chans}")
        for w in where:
            self.git(self.dev, "push", "-q", w, "main")

    def asked(self):
        return [x for x in self.api_paths() if "actions/workflows" in x]

    def test_a_rollback_asks_nothing(self):
        self.api(self.runs(("completed", "failure")), live=live_api(("completed", "failure")))
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.lane()), 1)
        self.assertEqual(self.asked(), [])

    def test_a_beta_that_catches_up_with_stable_is_not_held(self):
        """beta behind stable on main and on the public repo (a release's
        publish left it so): `promote.sh <stable's release>` moves beta along.
        The public repo serves that release on stable already, so the
        fast-lane tag moves no release to new users: no check is asked,
        though stable's release has no live install that passed (one tagged
        before live-install.yml existed); and main never moves without its tag."""
        self.channels_on("origin", str(self.public), stable="v0.3.0", beta="v0.2.0")
        self.live(("completed", "failure"))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(), {"stable": "v0.3.0", "beta": "v0.3.0"})
        self.assertEqual(len(self.lane()), 1)
        self.assertEqual(self.asked(), [])

    def test_a_rollback_carrying_an_unchecked_move_is_refused_before_landing(self):
        """main names for beta a release no promote checked (a hand edit
        landed); a stable rollback's fast-lane tag would carry that move to
        the public repo. Refused before anything lands, naming the way out:
        beta back on main first."""
        self.channels_on(str(self.public), stable="v0.2.0", beta="v0.2.0")
        self.channels_on("origin", stable="v0.2.0", beta="v0.3.0")
        head = self.head()
        failed = {"workflow_runs": [{"id": 4343, "status": "completed", "conclusion": "failure"}]}
        self.api(self.ci, live=dict({"branch=v0.3.0&per_page": failed}, **live_api()))
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("The fast-lane tag moves beta forward to v0.3.0 on the public repo (beta: v0.2.0 "
                      "there): the checks of a forward promote first.", r.stdout)
        self.assertIn("The fast-lane tag would move beta forward to v0.3.0 on the public repo, and v0.3.0 "
                      "has not passed the checks above — nothing changed. To go on: beta → v0.3.0 rides "
                      "on this promote's fast-lane tag, from main's channels.json: move beta back on main "
                      "first (scripts/promote.sh v0.2.0 beta, a move back, held to no check), then run "
                      "this again", " ".join(r.stderr.split()))
        self.assertEqual(self.head(), head)
        self.assertEqual(self.origin_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})
        self.assertEqual(self.lane(), [])
        # The way out it names works.
        r = self.promote("v0.2.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(), {"stable": "v0.1.0", "beta": "v0.2.0"})

    def test_the_same_promote_run_again_asks_nothing(self):
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.gh_log.unlink(missing_ok=True)
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.asked(), [])
        self.assertEqual(len(self.lane()), 1)

    def test_a_promote_whose_pull_request_waited_gets_its_tag_once_merged(self):
        self._stub("house", LAND_WAITS)
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self._stub("house", HOUSE_STUB)
        self.git(self.dev, "push", "-q", "origin", "main")      # the pull request merged
        self.gh_log.unlink(missing_ok=True)
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # (stable's move to v0.3.0 is asked again before its tag: beta's
        # serving it on the public repo is not stable's)
        self.assertEqual(len([x for x in self.asked() if "live-install.yml/runs" in x]), 1)
        self.assertEqual(len(self.lane()), 1)

    def test_a_rollback_is_not_held_to_it(self):
        self.live(("completed", "failure"))
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(), {"stable": "v0.1.0", "beta": "v0.3.0"})
        self.assertFalse([x for x in self.api_paths() if "live-install" in x])

    def test_the_jobs_it_needs_are_the_workflows_machines(self):
        """LIVE_JOBS begins the name of each job live-install.yml runs: its
        matrix's machines, one Linux and one macOS, its job named for them."""
        wf = (REPO / ".github" / "workflows" / "live-install.yml").read_text(encoding="utf-8")
        sh = (REPO / "scripts" / "promote.sh").read_text(encoding="utf-8")
        need = re.search(r'^LIVE_JOBS="([^"]*)"$', sh, re.M).group(1).split()
        oses = re.search(r"^        os: \[([^\]]*)\]$", wf, re.M).group(1)
        oses = [o.strip() for o in oses.split(",")]
        self.assertIn("    name: ${{ matrix.os }} / the release's own installer\n", wf)
        self.assertEqual(sorted(need), ["macos-", "ubuntu-"])
        self.assertEqual(sorted(p for p in need for o in oses if o.startswith(p)), sorted(need))
        self.assertEqual(len(oses), len(need))
        self.assertIn("tags: [\"v*.*.*\"]", wf)
        # The site's line: the same machines and push, its jobs named for them
        # too (site_line reads them with LIVE_JOBS).
        site = (REPO / ".github" / "workflows" / "live-install-site.yml").read_text(encoding="utf-8")
        self.assertIn(f"        os: [{', '.join(oses)}]\n", site)
        self.assertIn("    name: ${{ matrix.os }} / the site's line\n", site)
        self.assertIn("tags: [\"v*.*.*\"]", site)
        self.assertIn('SITE_WORKFLOW=live-install-site.yml\n', sh)

    def promote_said(self, **site):
        """A forward promote, the gate's run passed, the site's line's run
        as `site` says (live_api's site and site_jobs): it moves stable."""
        self.api(self.ci, live=live_api(**site))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0", "the site's line is no gate")
        return r

    def test_the_site_lines_failure_is_said_and_holds_nothing(self):
        r = self.promote_said(site=(("completed", "failure"),))
        self.assertIn(f"⚠ WARNING: {self.SITE} did NOT pass on v0.3.0: live-install-site.yml failed on "
                      f"v0.3.0 (failure): {self.SITE_URL}\n", r.stderr)

    def test_a_site_line_job_that_failed_is_said(self):
        r = self.promote_said(site_jobs=(("success", "ubuntu-24.04 / the site's line"),
                                         ("failure", "macos-15 / the site's line")))
        self.assertIn(f"⚠ WARNING: {self.SITE} did NOT pass on v0.3.0: live-install-site.yml on v0.3.0 "
                      "did not pass on every job (a skipped job is no pass): macos-15 / the site's line "
                      f"(failure) — {self.SITE_URL}\n", r.stderr)

    def test_a_site_line_still_running_is_said_not_waited_for(self):
        r = self.promote_said(site=(("in_progress", None),))
        self.assertIn(f"⚠ WARNING: {self.SITE} is still running for v0.3.0 (not waited for): "
                      f"{self.SITE_URL} — its verdict is on that page.\n", r.stderr)
        self.assertNotIn("repos/taxjson/taxjson/actions/runs/4545", self.api_paths(), "never polled")
        # The gate's run has passed: the gate does not wait, so the site's
        # line is read and said once (the third review of 2026-12-09: it was
        # read again at once, and said twice).
        self.assertEqual(len([x for x in self.api_paths() if "live-install-site.yml/runs" in x]), 1)
        self.assertEqual(r.stderr.count("is still running for v0.3.0 (not waited for)"), 1)

    def test_a_site_line_still_running_is_read_again_after_the_gates_wait(self):
        """The review of 2026-12-09: a promote started while both runs go
        said "still running" and never read the site's verdict again. Read
        before the gate's wait, and again once it is over."""
        self.api(self.ci, live=live_api(("in_progress", None), then=("completed", "success"),
                                        site=(("in_progress", None),)))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("live-install.yml for v0.3.0 is still running — waiting for it", r.stdout)
        self.assertEqual(len([x for x in self.api_paths() if "live-install-site.yml/runs" in x]), 2)
        self.assertEqual(r.stderr.count("is still running for v0.3.0 (not waited for)"), 2)

    def test_a_site_line_that_has_finished_is_read_once(self):
        self.promote_said()
        self.assertEqual(len([x for x in self.api_paths() if "live-install-site.yml/runs" in x]), 1)

    def test_a_site_line_that_cannot_be_read_is_said_so(self):
        # A verdict GitHub did not give (here no answer at all: until the first
        # release that carries live-install-site.yml is public, GitHub knows no
        # such workflow) is not "did NOT pass".
        r = self.promote_said(site=None)
        self.assertIn(f"⚠ WARNING: {self.SITE} could not be read for v0.3.0: Could not ask GitHub about "
                      "live-install-site.yml for v0.3.0", r.stderr)
        self.assertNotIn("did NOT pass", r.stderr)

    def test_the_promotes_wait_outlasts_the_jobs_limit(self):
        """The job's limit follows its pip builds (45 minutes was set for
        four), and live_gate waits longer than the limit for a run still going:
        a run cut short by its limit refuses the promote (the review of
        2026-12-09: eleven builds under the limit set for nine)."""
        words = {"nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13}
        sh = (REPO / "scripts" / "promote.sh").read_text(encoding="utf-8")
        wait = int(re.search(r'TAXJSON_CI_WAIT_MINS="\$\{TAXJSON_CI_WAIT_MINS:-(\d+)\}" bash scripts/github-ci.sh',
                             sh).group(1))
        for name in ("live-install.yml", "live-install-site.yml"):
            with self.subTest(workflow=name):
                wf = (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")
                limit = int(re.search(r"\n    timeout-minutes: (\d+)\n", wf).group(1))
                self.assertGreater(wait, limit)
        wf = (REPO / ".github" / "workflows" / "live-install.yml").read_text(encoding="utf-8")
        builds = words[re.search(r"About (\w+) copies built with pip", wf).group(1)]
        limit = int(re.search(r"\n    timeout-minutes: (\d+)\n", wf).group(1))
        self.assertGreaterEqual(limit, builds * 45 // 4, "about eleven minutes a build")

    def test_no_site_line_run_is_said(self):
        r = self.promote_said(site=())
        self.assertIn(f"⚠ WARNING: {self.SITE} has no run for v0.3.0: no live-install-site.yml run "
                      "for the push of its tag", r.stderr)

    # live-install.yml as a release tagged before TJ-5860 has it: the site's line.
    SITE_WORKFLOW = "        run: bash scripts/live_install_check.sh --release \"$REF_NAME\"\n"
    OWN = "The installer it ran: v0.5.0's own installer (install.sh at the tag)."
    SITE_RAN = ("The installer it runs: the site's line (the website's wrapper, which runs the installer of the "
                "release stable names: v0.4.0's live-install.yml predates the run of its own installer).")
    NONE_RAN = ("The installer it runs: none: v0.6.0's tree has no live-install.yml, so the push of its tag "
                "starts no such run.")

    def tag_three_kinds(self):
        """v0.4.0 tagged with the site's line in its live-install.yml, v0.5.0
        with its own installer (and a --repo), v0.6.0 with no such workflow;
        each published."""
        own = ("        run: bash scripts/live_install_check.sh --installer install.sh "
               "--repo https://github.com/taxjson/taxjson.git --release \"$REF_NAME\"\n")
        wf = self.dev / ".github" / "workflows" / "live-install.yml"
        for tag, text in (("v0.4.0", self.SITE_WORKFLOW), ("v0.5.0", own), ("v0.6.0", None)):
            if text is None:
                wf.unlink()
            else:
                wf.write_text(text)
            self.git(self.dev, "add", "-A")
            self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
            self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
            self.git(self.dev, "push", "-q", "origin", "main", tag)
            self.git(self.dev, "push", "-q", str(self.public), tag)

    def test_a_refusal_names_the_installer_the_run_checked(self):
        """live-install.yml in the tag's tree says which installer its run
        checked: the release's own (--installer install.sh) here; the site's
        line and none are refused before any run is read
        (test_a_release_not_run_with_its_own_installer_is_refused_at_once)."""
        self.tag_three_kinds()
        h = self.head()
        self.live(("completed", "failure"))
        r = self.promote("v0.5.0")
        self.assertRefused(r, "The live install of v0.5.0 on the public repo has not passed on "
                              "Linux and macOS (above) — nothing changed.", h)
        self.assertIn(self.OWN, " ".join(r.stderr.split()))

    def test_a_pass_says_the_installer_it_passed_with(self):
        """Backlog TJ-5883: a pass names the installer the run checked, on a
        line of its own, after the run's own verdict."""
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        passed = f"✓ live-install.yml passed on v0.3.0 (live-install.yml, {self.URL})"
        said = ("✓ The live install of v0.3.0 passed on Linux and macOS with v0.3.0's own installer "
                "(install.sh at the tag).\n")
        self.assertIn(said, r.stdout)
        self.assertLess(r.stdout.index(passed), r.stdout.index(said))
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0")

    def test_a_release_not_run_with_its_own_installer_is_refused_at_once(self):
        """Backlog TJ-5883 (the re-read's fix sketch; the owner's rule,
        nothing silent that can give a wrong result; the review of
        2026-12-10): a release tagged before TJ-5860, whose live-install.yml
        runs the site's line (the installer of the release stable named that
        day), or one whose tree has no such workflow, can never count, so it
        is refused before anything is asked: no question to GitHub (neither
        CI nor the live install nor the site's line), no wait, no word of a
        re-run, whatever its run says (passed, failed, still going); the next
        release goes on."""
        self.tag_three_kinds()
        h = self.head()
        for tag, ran in (("v0.4.0", self.SITE_RAN), ("v0.6.0", self.NONE_RAN)):
            for run, then in ((("completed", "success"), None), (("completed", "failure"), None),
                              (("in_progress", None), ("completed", "success"))):
                with self.subTest(tag=tag, run=run):
                    self.live(run, then=then)
                    self.gh_log.unlink(missing_ok=True)
                    r = self.promote(tag)
                    self.assertRefused(r, f"No live install of {tag} can count: its run does not check "
                                          f"{tag}'s own installer — nothing changed.", h)
                    said = " ".join(r.stderr.split())
                    self.assertIn(ran, said)
                    self.assertIn("a release tagged before live-install.yml ran the release's own installer "
                                  "(backlog TJ-5860, TJ-5883) goes no further, whatever its run says; release "
                                  "the next patch", said)
                    self.assertEqual(self.api_paths(), [], "nothing asked of GitHub")
                    out = r.stdout + r.stderr
                    for word in ("rerun", "re-run", "waiting", "✓ The live install of", "The site's line"):
                        self.assertNotIn(word, out)
        self.live(("completed", "success"))
        r = self.promote("v0.5.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓ The live install of v0.5.0 passed on Linux and macOS with v0.5.0's own installer", r.stdout)

    def test_a_tag_moving_a_channel_to_such_a_release_says_no_again(self):
        """The fast-lane tag's checks (lane_gates) for a release main names
        whose run is not its own installer's: refused at once as above, and
        the way out never says to run again once it has passed (it never
        will; the review of 2026-12-10)."""
        self.tag_three_kinds()
        (self.dev / "channels.json").write_text(json.dumps({"stable": "v0.2.0", "beta": "v0.4.0"}, indent=2) + "\n")
        self.git(self.dev, "commit", "-q", "-am", "beta by hand")
        self.git(self.dev, "push", "-q", "origin", "main")
        h = self.head()
        for args, way in (
                (("v0.2.0",), "To go on: beta → v0.4.0 rides on this promote's fast-lane tag, from main's "
                              "channels.json: move beta back on main first (scripts/promote.sh v0.3.0 beta, a move "
                              "back, held to no check), then run this again."),
                (("v0.4.0", "beta"), "To go on: v0.4.0 goes no further (above): promote a later release.")):
            with self.subTest(args=args):
                self.gh_log.unlink(missing_ok=True)
                r = self.promote(*args)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                said = " ".join(r.stderr.split())
                self.assertIn("No live install of v0.4.0 can count: its run does not check v0.4.0's own installer",
                              said)
                self.assertIn("The fast-lane tag would move beta forward to v0.4.0 on the public repo, and v0.4.0 "
                              "has not passed the checks above — nothing changed. " + way, said)
                self.assertNotIn("has passed them", said)
                self.assertEqual([x for x in self.api_paths() if "live-install" in x or "tests.yml" in x], [])
                self.assertEqual(self.head(), h)


class TestDevSetupHook(_Sandbox):
    """scripts/dev-setup.sh --hook-only installs the pre-push hook into
    the clone's own hooks folder (--git-common-dir), from a worktree too,
    whether or not a global core.hooksPath is set."""

    # The shape of a global hook that chains to the repo's own one.
    _CHAIN = ('#!/bin/sh\ninput="$(cat)"\n'
              'own="$(git rev-parse --git-common-dir)/hooks/pre-push"\n'
              'if [ -x "$own" ]; then printf \'%s\\n\' "$input" | "$own" "$@"; '
              'exit $?; fi\nexit 0\n')

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.origin))
        self.clone = self.d / "clone"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.clone))
        self.git(self.clone, "symbolic-ref", "HEAD", "refs/heads/main")
        (self.clone / "scripts" / "hooks").mkdir(parents=True)
        for f in ("dev-setup.sh", "check-pii.sh"):
            shutil.copy(REPO / "scripts" / f, self.clone / "scripts" / f)
        shutil.copy(REPO / "scripts" / "hooks" / "pre-push",
                    self.clone / "scripts" / "hooks" / "pre-push")
        (self.clone / ".gitignore").write_text("scripts/\n")
        (self.clone / "a.txt").write_text("a\n")
        self.git(self.clone, "add", "-A")
        self.git(self.clone, "commit", "-q", "-m", "a")
        self.git(self.clone, "push", "-q", "origin", "main")
        self.wt = self.d / "wt"
        self.git(self.clone, "worktree", "add", "-q", "-b", "feature",
                 str(self.wt))
        # The worktree has its own copy of the (ignored) scripts.
        shutil.copytree(self.clone / "scripts", self.wt / "scripts")
        self.hook = self.clone / ".git" / "hooks" / "pre-push"

    def global_hooks(self, body):
        g = self.d / "globalhooks"
        g.mkdir(exist_ok=True)
        if body is not None:
            self._stub("pre-push", body, where=g)
        cfg = self.d / "gitconfig"
        cfg.write_text(f"[core]\n\thooksPath = {g}\n")
        self.env["GIT_CONFIG_GLOBAL"] = str(cfg)

    def setup_hook(self, cwd):
        return subprocess.run(
            ["bash", str(cwd / "scripts" / "dev-setup.sh"), "--hook-only"],
            cwd=cwd, capture_output=True, text=True, env=self.env)

    def test_from_a_worktree_with_a_chaining_global_hook(self):
        self.global_hooks(self._CHAIN)
        r = self.setup_hook(self.wt)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"pre-push hook installed: {self.hook}", r.stdout)
        self.assertIn("which chains to the hook above", r.stdout)
        self.assertNotIn("WARNING", r.stdout)
        self.assertTrue(os.access(self.hook, os.X_OK))
        self.assertIn("taxjson pre-push wrapper", self.hook.read_text())
        # A real push from the worktree: global hook -> the clone's
        # wrapper -> the worktree's own scripts/hooks/pre-push.
        self.git(self.wt, "tag", "stray-tag")
        r = subprocess.run(["git", "push", "-q", "origin", "stray-tag"],
                           cwd=self.wt, capture_output=True, text=True,
                           env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("stray-tag: not a release tag", r.stderr)
        self.assertEqual(self.git(self.wt, "ls-remote", "--tags", "origin"),
                         "")
        # Idempotent: a re-run replaces its own wrapper.
        r = self.setup_hook(self.clone)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pre-push hook installed", r.stdout)

    def test_global_hook_that_does_not_chain_is_named(self):
        self.global_hooks("#!/bin/sh\nexit 0\n")
        r = self.setup_hook(self.clone)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.hook.is_file())
        self.assertIn("WARNING: core.hooksPath=", r.stdout)
        self.assertIn("will NOT run on push", r.stdout)

    def test_old_symlink_replaced_foreign_hook_left_alone(self):
        self.hook.parent.mkdir(exist_ok=True)
        os.symlink("../../scripts/hooks/pre-push", self.hook)
        r = self.setup_hook(self.clone)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.hook.is_symlink())
        self.assertIn("taxjson pre-push wrapper", self.hook.read_text())
        self.hook.write_text("#!/bin/sh\necho mine\n")
        r = self.setup_hook(self.clone)
        self.assertIn("already exists and is not ours", r.stdout)
        self.assertEqual(self.hook.read_text(), "#!/bin/sh\necho mine\n")


class TestSecretPatterns(_Sandbox):
    """scripts/check-pii.sh: known secret formats and a high-entropy value
    after a key / secret / token name; a pii-ok comment marker lets a
    test fixture through. Every secret here is assembled at run time."""

    def scan(self, text, mode="--text"):
        return subprocess.run(
            ["bash", str(REPO / "scripts" / "check-pii.sh"), mode],
            capture_output=True, text=True, input=text, env=self.env)

    RANDOM = "Zx9Qm2Lp7Rt4Vw8Ys3Bn6Kd1Hf5Jg0Ca"

    def test_known_formats_fire_and_stay_hidden(self):
        hits = {
            "pem rsa": "-----BEGIN " + "RSA PRIVATE KEY-----",
            "pem pkcs8": "-----BEGIN " + "PRIVATE KEY-----",
            "pem openssh": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
            "anthropic": "key sk-" + "ant-api03-" + "aB3_dE5-" * 4,
            "slack": "SLACK " + "xoxb-" + "4071" * 3 + "-aB3dE5gH7k",
            "github oauth": "gho_" + "aB3dE5" * 6,
            "github server": "x ghs_" + "aB3dE5" * 6,
            "github user": "ghu_" + "aB3dE5" * 6,
            "github refresh": "ghr_" + "aB3dE5" * 6,
            "github pat": "github_" + "pat_" + "11ABCD" * 6,
            "aws": "id AKIA" + "ABCDEFGHIJ234567",
        }
        for label, text in hits.items():
            r = self.scan(text + "\n")
            self.assertEqual(r.returncode, 1, label + r.stdout)
            self.assertIn("credential-looking string", r.stdout, label)
            self.assertIn("<content hidden>", r.stdout, label)
            self.assertNotIn(text.split()[-1][6:], r.stdout, label)

    def test_high_entropy_value_after_a_key_name(self):
        hits = ["private_key: " + self.RANDOM,
                '{"apiKey": "' + self.RANDOM + '"}',
                "SLACK_BOT_TOKEN=" + self.RANDOM,
                "client_secrets = '" + self.RANDOM.lower() + "'"]
        for text in hits:
            r = self.scan(text + "\n")
            self.assertEqual(r.returncode, 1, text + r.stdout)
            self.assertIn("high-entropy value", r.stdout, text)
            self.assertNotIn(self.RANDOM[4:], r.stdout)
        misses = ["cache_key = " + "the_example_summary_for_2025_books",
                  "sort_key: " + "a" * 30 + "1",
                  "monkey = " + self.RANDOM[:20],
                  "keys = " + "ExampleRecord.__dataclass_fields__"]
        for text in misses:
            r = self.scan(text + "\n")
            self.assertEqual(r.returncode, 0, text + r.stdout)

    def test_pii_ok_marker_allows_a_fixture(self):
        pem = "-----BEGIN " + "PRIVATE KEY-----"
        self.assertEqual(self.scan(pem + "\n").returncode, 1)
        self.assertEqual(self.scan(pem + "  # pii-ok (test fixture)\n")
                         .returncode, 0)
        line = "private_key = " + self.RANDOM
        diff = ("diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n"
                "@@ -0,0 +1,2 @@\n+" + line + "\n+ok = 1\n")
        r = self.scan(diff, "--diff")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("high-entropy value", r.stdout)
        r = self.scan(diff.replace(line, line + "  # pii-ok"), "--diff")
        self.assertEqual(r.returncode, 0, r.stdout)


class TestSecretsWorkflow(unittest.TestCase):
    """The CI gitleaks job: a pinned, checksum-verified release, read-only,
    no persisted credentials, the base branch's allowlist on a PR."""

    def test_gitleaks_job(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        job = wf[wf.index("\n  secrets:\n"):wf.index("\n  pr-commits:\n")]
        for part in ("V=8.28.0", "gitleaks_${V}_linux_${A}.tar.gz",
                     "X64) A=x64 S=a65b5253807a68ac0cafa4414031fd740aeb55f54fb7e55f386acb52e6a840eb ;;",
                     "ARM64) A=arm64 S=eff65261156100e5d94a6b3dec313d532fddfe19ae1590bf7a2b4f2699128356 ;;",
                     "*) echo \"no pinned gitleaks for $RUNNER_ARCH\" >&2; exit 1 ;;",
                     "echo \"$S  gl.tgz\" | sha256sum -c -",
                     "permissions:\n      contents: read",
                     "persist-credentials: false", "fetch-depth: 0",
                     "timeout-minutes:", 'git show "$BASE:.gitleaks.toml"',
                     "--redact", "--exit-code 1"):
            self.assertIn(part, job)
        runs = re.findall(r"run: \|\n(.*?)(?=\n      - |\Z)", job, re.S)
        self.assertEqual(len(runs), 2)        # the scan, the regression
        for run in runs:
            self.assertNotIn("${{", run)      # event data only via env
        # The checksum is verified before the binary is unpacked or run.
        self.assertLess(runs[0].index("sha256sum -c"),
                        runs[0].index("tar -xzf"))
        cfg = (REPO / ".gitleaks.toml").read_text()
        self.assertIn("useDefault = true", cfg)
        # No word-list allowlist (tests/features/repo_checks/test_release_and_ci_hardening.py).
        self.assertNotRegex(cfg, r"(?m)^\[\[allowlists\]\]")

    # The tracked files pass gitleaks, and the regression script proves
    # the config: tests/features/repo_checks/test_release_and_ci_hardening.py, TestGitleaks.


class TestWorkflowHygiene(unittest.TestCase):
    """Every CI job has a timeout and every checkout persists no token;
    the pull-request template asks for the gate and synthetic data."""

    def test_timeouts_and_checkouts(self):
        wf = (REPO / ".github" / "workflows" / "tests.yml").read_text()
        jobs = wf[wf.index("\njobs:\n"):]
        blocks = re.split(r"\n  (?=[a-z][a-z0-9-]*:\n)", jobs)[1:]
        self.assertGreaterEqual(len(blocks), 6)
        for b in blocks:
            name = b.split(":", 1)[0]
            # (a number, or the public repo's and the dev runner's: the
            # suite jobs, TJ-5869)
            self.assertRegex(b, r"\n    timeout-minutes: (?:\d+|\$\{\{ github\.repository == "
                                r"'taxjson/taxjson' && \d+ \|\| \d+ \}\})\n", name)
            steps = b.split("\n      - ")
            for st in steps:
                if "uses: actions/checkout@" in st:
                    self.assertIn("persist-credentials: false", st, name)

    def test_pull_request_template(self):
        t = (REPO / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text()
        self.assertIn("`scripts/ci.sh` passes locally", t)
        self.assertIn("- [ ] Test data is synthetic only", t)
        self.assertIn("No personal data", t)


class TestCheckPublic(_Sandbox):
    """scripts/check-public.sh reads what GitHub serves beside the code
    (stub gh, read-only) and scans it with check-pii.sh."""

    def setUp(self):
        super().setUp()
        self.env["TAXJSON_SLUG"] = "taxjson/taxjson"

    def run_check(self, **public):
        f = self.d / "api.json"
        f.write_text(json.dumps(_public_api(**public)))
        self.env["GH_STUB_API"] = str(f)
        return subprocess.run(["bash", str(REPO / "scripts" / "check-public.sh")],
                              capture_output=True, text=True, env=self.env)

    URL = "https://github.com/taxjson/taxjson/issues/"

    def test_clean_and_read_only(self):
        r = self.run_check(
            releases=[{"tag_name": "v1.0.0", "name": "taxjson v1.0.0",
                       "body": "- Faster runs.\r\n- Fix a typo."}],
            issues=[{"html_url": self.URL + "3", "title": "Crash on import",
                     "body": "Steps: run on the demo CSV."}],
            issue_comments=[{"html_url": self.URL + "3#issuecomment-9",
                             "body": "Thanks, fixed."}])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("check-public: clean — what GitHub serves for "
                      "taxjson/taxjson: 1 releases, 1 issues, 1 "
                      "issue-comments, 0 review-comments, 0 commit-comments",
                      r.stdout)
        calls = [c for c in self.gh_calls() if c[0] == "api"]
        self.assertEqual(len(calls), 5)
        for c in calls:                       # GETs only
            self.assertEqual(c[:2], ["api", "--paginate"], c)
            self.assertFalse({"-X", "--method", "-f", "-F", "--input"} & set(c))

    def test_hits_are_masked_and_located(self):
        r = self.run_check(
            issues=[{"html_url": self.URL + "3", "title": "ok", "body": "ok"},
                    {"html_url": self.URL + "4", "title": "Import fails",
                     "body": f"Hi, I am {_NAME}.\nTotal {_AMOUNT}."}],
            review_comments=[{"html_url": self.URL.replace("issues", "pull")
                              + "5#discussion_r1",
                              "body": "mail me: quinn" + "@corp.io"}])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("!! issues of taxjson/taxjson:", r.stdout)
        self.assertIn("private denylist match", r.stdout)
        self.assertIn(f"   in {self.URL}4:\n", r.stdout)
        self.assertNotIn(f"in {self.URL}3:", r.stdout)
        self.assertIn("!! review-comments of taxjson/taxjson:", r.stdout)
        self.assertIn("pull/5#discussion_r1:", r.stdout)
        self.assertNotIn(_NAME, r.stdout + r.stderr)
        self.assertNotIn("corp.io", r.stdout + r.stderr)
        # An amount in an issue is the reporter's business; in a release
        # note (scanned as a message) it is refused.
        self.assertNotIn("money amount", r.stdout)
        r = self.run_check(releases=[{"tag_name": "v1.0.0", "name": "n",
                                      "body": f"Totals {_AMOUNT} now."}])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("money amount", r.stdout)
        self.assertIn("in release v1.0.0:", r.stdout)

    def test_cannot_check_fails_closed(self):
        f = self.d / "api.json"
        table = _public_api()
        table["repos/taxjson/taxjson/issues/comments?"] = {"__fail__": 1}
        f.write_text(json.dumps(table))
        self.env["GH_STUB_API"] = str(f)
        r = subprocess.run(["bash", str(REPO / "scripts" / "check-public.sh")],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("could not read the issue-comments", r.stderr)
        self.env["GH_STUB_AUTH"] = "fail"
        r = self.run_check()
        self.assertEqual(r.returncode, 2)
        self.assertIn("not logged in", r.stderr)
        env = dict(self.env, PATH=self.path_without("gh"))
        r = subprocess.run(["bash", str(REPO / "scripts" / "check-public.sh")],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("gh is not installed", r.stderr)


class TestPromotePublicGate(_PromoteRepo):
    def test_a_hit_on_github_stops_a_forward_promote(self):
        self.api(self.runs(("completed", "success")), public={
            "issue_comments": [{"html_url": "https://github.com/taxjson/"
                                "taxjson/issues/2#issuecomment-1",
                                "body": f"signed, {_NAME}"}]})
        r = self.promote("v0.3.0")
        self.assertIn("!! issue-comments of taxjson/taxjson:", r.stdout)
        self.assertRefused(r, "scripts/check-public.sh refused")
        # A rollback is not held to it (beta back to stable's release).
        r = self.promote("v0.2.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels()["beta"], "v0.2.0")

    def test_skipped_with_a_warning_without_gh(self):
        self.env["GH_STUB_AUTH"] = "fail"
        r = self.promote("v0.3.0", TAXJSON_PROMOTE_IGNORE_CI="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("issues and comments on GitHub NOT scanned", r.stderr)
        self.assertEqual(self.origin_channels()["stable"], "v0.3.0")


if __name__ == "__main__":
    unittest.main()
