"""Release channels (owner request): tag → latest, promote → beta/stable.

channels.json parsing, scripts/promote.sh's refusals and commit, the
installer's channel resolution (stable default, beta, latest, a release
named once, the remembered channel, never backwards, only annotated
tags on main), `tjs channels --json`, `promote` refusing without a
development checkout, and `deploy` retired. Every git remote here is a
local temporary repository: nothing touches the network.

Formerly: test_fix_release_channels
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
import _paths
from _support.release_channel_repos import REPO, GIT_ENV, _channels_json, _Repos, _Installer
from _support.release_repo import _ReleaseRepo, public_remote
from _support.release_changelog import RELEASE, releases
from _support.suite_unpublished import PUBLISH_TOML, unpublished_text
from taxjson.lib import channels as ch
from taxjson.lib.json_contract import SCHEMAS

SRC = REPO / "src"

# The publish kit these tests model (backlog TJ-5729): the revision its
# publisher/publish.py and gate/gate.py were read at. scripts/promote.sh and
# scripts/release.sh name the same one; each copy of a kit rule, there and
# here, cites the kit function it copies ("kit-v17: FILE FUNCTION"), held by
# `TestTheKitModelNamesItsRevision`. The publisher's kit_ref is kit-v15 or
# later (the owner, 2026-12-09): kit-v15 is the first with B-019, a release
# that keeps the public copy of channels.json.
KIT_REVISION = "kit-v17 722ac87d9bb6ddbe1cb1c4349f795528e937f92c"

# The publisher's fast-lane gate, as these tests hold promote.sh to it
# (backlog TJ-5655). Copies of `ROLLBACK` and `VERSION` in the publish
# kit's gate/gate.py, which lives outside this repository and is never
# imported: its `channel_check` refuses a channels.json that moves a
# channel backwards against the public file unless the fast-lane tag's
# message states exactly those moves, one line each.
# (kit-v17: gate/gate.py channel_check)
KIT_ROLLBACK = re.compile(r"rollback (\S+) (v\d+\.\d+\.\d+) → (v\d+\.\d+\.\d+)")
KIT_VERSION = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def _kit_stated(message):
    """The moves a tag's message states, read as channel_check reads
    them: each line stripped, matched whole."""
    return {m.groups() for m in (KIT_ROLLBACK.fullmatch(ln.strip())
                                 for ln in message.split("\n")) if m}


def _kit_moved_back(old, new):
    """The moves channel_check wants stated: (channel, from, to) for each
    channel `new` names an older release for than `old` does."""
    def version(tag):
        m = KIT_VERSION.fullmatch(tag) if isinstance(tag, str) else None
        return tuple(int(x) for x in m.groups()) if m else None
    return {(k, old[k], new[k]) for k in new
            if version(old.get(k)) and version(new[k]) < version(old[k])}


# What the publisher's fast lane does with the waiting tags (backlog
# TJ-5659), as these tests hold promote.sh to it: a copy of the order and
# the rules of the publish kit's publisher/publish.py `fast_lane`, never
# imported. The dev repo's channels-* tags not done, in name order; each
# against the public main as it is then: a tag that names no commit is
# blocked; a channels.json equal to the public one changes nothing; any
# other is gated (`channel_check`, above): refused and left waiting when
# its moves back are not stated exactly, blocked when it names a release
# the public repo does not have (`unpublished_tag`, a hit), else published
# as an "Update channels" commit dated as the tag. A blocked tag is done
# for good and supersedes nothing; one that publishes or changes nothing
# supersedes the refused ones before it: they never publish after it.
# (kit-v17: publisher/publish.py Project.fast_lane, Project.fast_lane_finish)
KIT_FAST_LANE_MESSAGE = "Update channels"


def _kit_entry(repo, rev, env):
    """channels.json as `rev` has it, compared by its mode and object id, or
    None: nothing there, a folder or a gitlink (a copy, never imported;
    kit-v17: gate/gate.py entry_at, copy_of)."""
    out = subprocess.run(["git", "ls-tree", "-z", "--full-tree", rev, "--", "channels.json"], cwd=repo,
                         capture_output=True, text=True, env=env).stdout
    for rec in out.split("\0"):
        meta, _, name = rec.partition("\t")
        if rec and name == "channels.json":
            mode, kind, sha = meta.split()
            return (mode, sha) if kind == "blob" else None
    return None


def _kit_lane_history(repo, base, env):
    """Every copy of channels.json the public main `base`'s history has had,
    None for no file once it had one and it went (kit-v17: gate/gate.py
    lane_history)."""
    out = subprocess.run(["git", "log", "-z", "--full-history", "-m", "--root", "--no-renames", "--raw",
                          "--no-abbrev", "--format=%x01", base, "--", "channels.json"], cwd=repo,
                         capture_output=True, text=True, env=env).stdout
    copies, tokens = set(), iter(out.split("\0"))
    for tok in tokens:
        tok = tok.lstrip("\n")
        if tok.startswith(":"):
            _old_mode, new_mode, _old, new = tok[1:].split()[:4]
            if next(tokens, "") != "channels.json":
                continue
            copies.add((new_mode, new) if new_mode != "000000" else None)
    return copies


def _kit_lane_check(repo, candidate, base, env):
    """Whether the publisher's gate takes release `candidate`'s
    channels.json against the public main `base` (a copy, never imported;
    kit-v17: gate/gate.py lane_keeps, lane_check; publisher/publish.py
    Project.lane_revs): not kept (the public repo never had the file), the
    public copy, one it had before, or a fast-lane tag's on origin (every
    channels-* tag that names a commit; "no file" too). `repo` holds `base`."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    history, kept = _kit_lane_history(repo, base, env), _kit_entry(repo, base, env)
    if kept is None and not history:
        return True
    own = _kit_entry(repo, candidate, env)
    if own == kept or own in history:
        return True
    for line in git("ls-remote", "origin", "refs/tags/channels-*").stdout.splitlines():
        ref = line.split("\t")[1]
        if ref.endswith("^{}"):
            continue
        git("fetch", "-q", "--no-tags", "--force", "origin", f"+{ref}:{ref}")
        if git("rev-parse", "-q", "--verify", f"{ref}^{{commit}}").returncode:
            continue
        if _kit_entry(repo, f"{ref}^{{commit}}", env) == own:
            return True
    return False


def _git_env(cwd, *args, env=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       env=dict(GIT_ENV, **(env or {})))
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout.strip()


# ------------------------------------------------------------ parsing
class TestParseChannels(unittest.TestCase):
    def test_valid_and_partial(self):
        self.assertEqual(ch.parse_channels(_channels_json()),
                         {"stable": "v0.2.0", "beta": "v0.3.0"})
        self.assertEqual(ch.parse_channels('{"stable": "v1.0.0"}'),
                         {"stable": "v1.0.0"})

    def test_refusals(self):
        for text, needle in (
                ("not json", "not valid JSON"),
                ('["v1.0.0"]', "must be a JSON object"),
                ('{"latest": "v1.0.0"}', "latest is always the newest"),
                ('{"gamma": "v1.0.0"}', "unknown channel"),
                ('{"stable": "1.0.0"}', "must name a release"),
                ('{"stable": "v1.0.0-rc1"}', "must name a release"),
                ('{"stable": 3}', "must name a release"),
                # TJ-5726: what a JSON reader takes and the installer refuses,
                # each named for what it is.
                ('{"st\\u0061ble": "v1.0.0"}', "not written as the installer reads it (an escape "
                                               "such as \\u0076"),
                ('{"stable": "v1\\u002e0.0"}', "an escape such as \\u0076"),
                ('{"stable": "main", "stable": "v1.0.0"}', "stable is named twice, and once as "
                                                         "'main', which is no release"),
                ('{"beta": null, "stable": "v1.0.0", "beta": "v1.0.0"}', "beta is named twice, "
                                                                        "and once as None")):
            with self.subTest(text=text):
                with self.assertRaises(ch.ChannelsError) as cm:
                    ch.parse_channels(text, "channels.json on main")
                self.assertIn(needle, str(cm.exception))
                self.assertIn("channels.json", str(cm.exception))

    def test_release_tags_newest_first_and_only_vXYZ(self):
        self.assertEqual(
            ch.release_tags(["v0.9.0", "v0.10.0", "v0.11.0-rc1", "v1.0",
                             "v0.10.0.1", "x"]),
            ["v0.10.0", "v0.9.0"])

    def test_beta_behind_stable_in_version_order(self):
        """TJ-5640: beta is never older than stable — v0.30.1 < v3.3.0 <
        v4.0.10, whatever the strings say."""
        behind = ch.beta_behind_stable
        for stable, beta in (("v4.0.9", "v4.0.10"), ("v0.30.1", "v3.3.0"),
                             ("v1.0.0", "v1.0.0")):
            self.assertIsNone(behind({"stable": stable, "beta": beta}))
        self.assertIsNone(behind({"stable": "v9.0.0"}))
        self.assertIsNone(behind({"beta": "v0.1.0"}))
        for stable, beta in (("v4.0.10", "v4.0.9"), ("v3.3.0", "v0.30.0"),
                             ("v1.0.0", "v0.99.99")):
            msg = behind({"stable": stable, "beta": beta})
            self.assertIn(f"beta ({beta}) is older than stable ({stable})", msg)
            self.assertIn(f"scripts/promote.sh {stable} beta", msg)
        self.assertIsNotNone(behind({"stable": "v3.3.0", "beta": "v0.30.1"}))

    def test_the_repos_channels_json(self):
        """channels.json on this branch parses, its beta is not older than
        its stable (TJ-5640); every release it names is a tag (when this
        clone has tags)."""
        got = ch.parse_channels((REPO / "channels.json").read_text())
        self.assertEqual(set(got), {"stable", "beta"})
        self.assertIsNone(ch.beta_behind_stable(got))
        r = subprocess.run(["git", "-C", str(REPO), "tag", "-l", "v*"],
                           capture_output=True, text=True)
        if r.returncode or not r.stdout.strip():
            self.skipTest("no release tags in this clone")
        tags = set(r.stdout.split())
        for name, tag in got.items():
            self.assertIn(tag, tags, name)


# ------------------------------------------------------------ promote.sh
class TestPromote(_Repos):
    live_workflow = True

    def promote(self, *args, stdin="", env=None):
        return subprocess.run(
            ["bash", str(self.dev / "scripts" / "promote.sh"), *args],
            cwd=self.d, capture_output=True, text=True, input=stdin,
            env=dict(GIT_ENV, PATH=self.path, **(env or {})))

    def head(self):
        return self.git(self.dev, "rev-parse", "HEAD")

    def fast_lane_tags(self):
        """{name: (commit, message)} of the channels-* tags on origin."""
        out = {}
        for line in self.git(self.dev, "ls-remote", "origin",
                             "refs/tags/channels-*").splitlines():
            sha, ref = line.split("\t")
            if ref.endswith("^{}"):
                continue
            name = ref[len("refs/tags/"):]
            self.git(self.dev, "fetch", "-q", "origin",
                     f"+{ref}:{ref}")
            # ("" for a tag that names a tree or a blob)
            commit = subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"{name}^{{commit}}"], cwd=self.dev,
                capture_output=True, text=True, env=GIT_ENV).stdout.strip()
            out[name] = (commit, self.git(self.dev, "tag", "-l", "--format=%(contents)",
                                          name).strip())
        return out

    def kit_needs(self, commit):
        """The rollbacks the publisher's gate wants stated for `commit`'s
        channels.json: against the public main's file, as it is now.
        (kit-v17: gate/gate.py channel_check)"""
        old = json.loads(self.git(self.d, "--git-dir", str(self.public),
                                  "show", "main:channels.json"))
        new = json.loads(self.git(self.dev, "show",
                                  f"{commit}:channels.json"))
        return _kit_moved_back(old, new)

    def kit_run(self):
        """One run of the publisher's fast lane (KIT_FAST_LANE_MESSAGE
        above): {tag: "published" | "nothing" | "refused" | "blocked" |
        "superseded"} for the tags it took. What it has done stays done
        across runs. (kit-v17: publisher/publish.py Project.fast_lane)"""
        done = self.__dict__.setdefault("_kit_done", set())
        lane = self.fast_lane_tags()
        took, waiting = {}, []
        for name in sorted(n for n in lane if n not in done):
            commit, message = lane[name]
            if not commit:                  # a tree or a blob: blocked, superseding nothing
                took[name] = "blocked"
                done.add(name)
                continue
            base = self.git(self.d, "--git-dir", str(self.public), "rev-parse", "main")
            if (self.git(self.dev, "rev-parse", f"{commit}:channels.json")
                    == self.git(self.d, "--git-dir", str(self.public), "rev-parse",
                                "main:channels.json")):
                took[name] = "nothing"
            else:
                old = json.loads(self.git(self.d, "--git-dir", str(self.public), "show",
                                          "main:channels.json"))
                new = json.loads(self.git(self.dev, "show", f"{commit}:channels.json"))
                # channel_check's form first: exactly the public file's channels
                # (publish.toml names none: its `want`), each a vX.Y.Z; else the
                # gate cannot finish and the tag waits (the review of 2026-12-09)
                if (set(new) != (set(old) or set(new))
                        or any(not KIT_VERSION.fullmatch(str(v)) for v in new.values())
                        or _kit_stated(message) != _kit_moved_back(old, new)):
                    took[name] = "refused"
                    waiting.append(name)
                    continue
                if set(new.values()) - self.public_tags():     # a hit
                    took[name] = "blocked"
                    done.add(name)
                    continue
                # The public main with the tag's channels.json, dated as the tag.
                self.git(self.dev, "fetch", "-q", str(self.public), "main")
                index = {"GIT_INDEX_FILE": str(self.d / "kit-index")}
                _git_env(self.dev, "read-tree", "FETCH_HEAD", env=index)
                blob = self.git(self.dev, "rev-parse", f"{commit}:channels.json")
                _git_env(self.dev, "update-index", "--add", "--cacheinfo",
                         f"100644,{blob},channels.json", env=index)
                tree = _git_env(self.dev, "write-tree", env=index)
                (self.d / "kit-index").unlink()
                date = self.git(self.dev, "for-each-ref", "--format=%(taggerdate:raw)",
                                f"refs/tags/{name}").split()[0] + " +0000"
                pushed = _git_env(self.dev, "commit-tree", tree, "-p", base, "-m",
                                  KIT_FAST_LANE_MESSAGE,
                                  env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})
                self.publish(f"{pushed}:refs/heads/main")
                took[name] = "published"
            done |= {name, *waiting}
            took.update((w, "superseded") for w in waiting)
            waiting = []
        return took

    def public_tags(self):
        return set(self.git(self.d, "--git-dir", str(self.public), "tag", "-l", "v*").split())

    def hand_tag(self, name, message, date=None, target="origin/main"):
        """A fast-lane tag made by hand on origin (`date`: its tagger date)."""
        _git_env(self.dev, "tag", "-a", name, target, "-m", message,
                 env={"GIT_COMMITTER_DATE": date} if date else None)
        self.git(self.dev, "push", "-q", "origin", name)

    def origin_main(self):
        return self.git(self.d, "--git-dir", str(self.origin), "rev-parse", "main")

    def public_channels(self):
        return json.loads(self.git(self.d, "--git-dir", str(self.public), "show",
                                   "main:channels.json"))

    def only_lane_tag(self):
        """The one fast-lane tag's (commit, message), checked as the
        publisher's gate checks it: it states exactly the moves back."""
        lane = self.fast_lane_tags()
        self.assertEqual(len(lane), 1, lane)
        (commit, message), = lane.values()
        self.assertEqual(_kit_stated(message), self.kit_needs(commit), message)
        return commit, message

    def test_forward_commits_channels_json_and_pushes(self):
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        self.publish("v0.4.0")
        (self.dev / "f.txt").write_text("staged, not promoted\n")
        self.git(self.dev, "add", "f.txt")
        tags = self.git(self.dev, "tag", "-l")
        # GitHub's CI is not reachable here (the gate itself is tested in
        # features.install.test_release_promote_and_secret_safeguards); the override says so loudly.
        before = self.git(self.dev, "rev-parse", "origin/main")
        r = self.promote("v0.4.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CI NOT checked", r.stderr)
        self.assertIn("stable → v0.4.0", r.stdout)
        # TJ-5640: beta (v0.3.0) was older than the new stable: it moves
        # along in the same commit, and the promote says so.
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.4.0", "beta": "v0.4.0"})
        self.assertIn("beta names v0.3.0, older than v0.4.0: it moves to "
                      "v0.4.0 in the same commit", r.stdout)
        self.assertIn("beta → v0.4.0 on main too (was v0.3.0", r.stdout)
        self.assertEqual(self.git(self.dev, "rev-list", "--count",
                                  f"{before}..origin/main"), "1")  # one commit
        msg = self.git(self.dev, "log", "-1", "--format=%B", "origin/main")
        self.assertEqual(msg, "Promote v0.4.0 to stable and beta\n\n"
                              "beta named v0.3.0, older than v0.4.0: it moves "
                              "with stable\n(beta is never older than "
                              "stable).")                     # no trailers
        files = self.git(self.dev, "show", "--name-only", "--format=",
                         "origin/main")
        self.assertEqual(files, "channels.json")               # only it
        self.assertEqual(self.git(self.dev, "show", "origin/main:channels.json"),
                         _channels_json("v0.4.0", "v0.4.0").strip())
        # No release tag; one fast-lane tag on the promote commit asks the
        # publisher to copy channels.json to the public repo.
        lane = self.fast_lane_tags()
        self.assertEqual([v for v in lane.values()],
                         [(self.git(self.dev, "rev-parse", "origin/main"),
                           "tjs channels: stable and beta → v0.4.0")])
        self.assertRegex(next(iter(lane)), r"^channels-\d{8}T\d{6}Z$")
        self.assertIn("asked the publisher for stable and beta → v0.4.0", r.stdout)
        self.assertEqual(set(self.git(self.dev, "tag", "-l").split())
                         - set(lane), set(tags.split()))
        # beta, with trailers from the environment only.
        self.git(self.dev, "tag", "-a", "v0.5.0", "-m", "taxjson v0.5.0")
        self.git(self.dev, "push", "-q", "origin", "v0.5.0")
        self.publish("v0.5.0")
        r = self.promote("0.5.0", "beta", env={
            "TAXJSON_PROMOTE_IGNORE_CI": "1",
            "TAXJSON_PROMOTE_TRAILERS": "Co-Authored-By: Pat <p@example.com>"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.4.0", "beta": "v0.5.0"})
        msg = self.git(self.dev, "log", "-1", "--format=%B", "origin/main")
        self.assertEqual(msg, "Promote v0.5.0 to beta\n\n"
                              "Co-Authored-By: Pat <p@example.com>")
        lane = self.fast_lane_tags()
        self.assertEqual(len(lane), 2)
        # A forward move states no rollback, and the publisher's gate
        # needs none (TJ-5655).
        for commit, message in lane.values():
            self.assertEqual(_kit_stated(message), set(), message)
            self.assertEqual(self.kit_needs(commit), set())
        # Again: the fast lane is already asked for.
        r = self.promote("v0.5.0", "beta")
        self.assertEqual(r.returncode, 0)
        self.assertIn("already points at v0.5.0", r.stdout)
        self.assertIn("waiting for the publisher", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)
        # Once the publisher has copied channels.json, nothing to do.
        self.publish("origin/main:refs/heads/main")
        r = self.promote("v0.5.0", "beta")
        self.assertEqual(r.returncode, 0)
        self.assertIn("beta points at v0.5.0 on the public repo", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)

    def release(self, tag):
        """An annotated release on main, pushed and published."""
        self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", tag)
        self.publish(tag)

    def set_channels(self, text):
        """origin/main's channels.json, by hand (as the publisher's copy)."""
        (self.dev / "channels.json").write_text(text)
        self.git(self.dev, "commit", "-q", "-am", "channels by hand")
        self.git(self.dev, "push", "-q", "origin", "main")

    def test_a_beta_equal_or_newer_than_stable_stays(self):
        """TJ-5640: stable moves beta only past it; beta never moves stable."""
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        self.release("v0.4.0")
        r = self.promote("v0.4.0", "beta", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.2.0", "beta": "v0.4.0"})
        # beta newer than the new stable: untouched.
        r = self.promote("v0.3.0", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.3.0", "beta": "v0.4.0"})
        self.assertNotIn("beta names", r.stdout)
        # beta equal to it: untouched.
        r = self.promote("v0.4.0", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.4.0", "beta": "v0.4.0"})
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%B",
                                  "origin/main"), "Promote v0.4.0 to stable")
        self.assertNotIn("beta → v0.4.0 on main too", r.stdout)
        self.assertIn("asked the publisher for stable → v0.4.0", r.stdout)

    def test_beta_never_goes_below_stable(self):
        h = self.head()
        # A rollback of beta past stable (v0.2.0) is refused before it asks.
        r = self.promote("v0.1.0", "beta", stdin="y\n")
        self.assertRefused(r, "beta would name v0.1.0, older than stable "
                              "(v0.2.0): beta is never older than stable", h)
        self.assertNotIn("move it BACK", r.stdout + r.stderr)
        # Back to stable's release itself is a rollback like any other,
        # stated in the fast-lane tag for the publisher (TJ-5655).
        r = self.promote("v0.2.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.2.0", "beta": "v0.2.0"})
        _commit, message = self.only_lane_tag()
        self.assertEqual(message, "tjs channels: beta → v0.2.0\n\n"
                                  "rollback beta v0.3.0 → v0.2.0")

    def test_stable_already_there_takes_an_older_beta_along(self):
        # A file that had beta behind stable before the rule: promoting
        # stable's own release again brings beta up, asking nothing.
        self.set_channels(_channels_json("v0.3.0", "v0.1.0"))
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.3.0", "beta": "v0.3.0"})
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s",
                                  "origin/main"), "Promote v0.3.0 to stable and beta")
        self.assertNotIn("move it BACK", r.stdout + r.stderr)
        self.assertNotIn("CI NOT checked", r.stderr)   # no release moves forward
        self.assertIn("✓ beta → v0.3.0 on main (was v0.1.0", r.stdout)
        self.assertNotIn("stable → v0.3.0 on main", r.stdout)

    def test_reads_channels_json_as_the_installer_does(self):
        # One line, beta first, stable twice: the last stable is the one
        # installers take (install.sh `named`, parse_channels' JSON).
        self.set_channels('{"stable": "v0.3.0", "beta": "v0.3.0", '
                          '"stable": "v0.1.0"}\n')
        self.assertEqual(ch.parse_channels(
            self.git(self.dev, "show", "origin/main:channels.json"))["stable"], "v0.1.0")
        r = self.promote("v0.2.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)   # forward: no question
        self.assertIn("stable → v0.2.0 on main (was v0.1.0)", r.stdout)
        # Written whole, in the usual layout.
        self.assertEqual(self.git(self.dev, "show", "origin/main:channels.json"),
                         _channels_json("v0.2.0", "v0.3.0").strip())

    def test_a_channels_json_the_installer_refuses_is_refused(self):
        for text in ('{"stable": "v0.2.0", "beta": "v0.3.0", "latest": "v0.3.0"}\n',
                     '{"stable": "v0.2.0", "beta": "0.3.0"}\n',
                     '{"stable": "v0.2.0" "beta": "v0.3.0"}\n'):
            with self.subTest(text=text):
                self.set_channels(text)
                h = self.head()
                r = self.promote("v0.3.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("origin/main's channels.json is not a JSON object "
                              "naming a vX.Y.Z release", r.stderr)
                self.assertEqual(self.head(), h, "a refusal commits nothing")

    def test_a_promote_that_landed_earlier_gets_its_fast_lane_tag(self):
        # The pull request merged after promote.sh stopped waiting: the
        # channel already names the release on main, the public repo not.
        (self.dev / "channels.json").write_text(_channels_json("v0.3.0"))
        self.git(self.dev, "commit", "-q", "-am", "Promote v0.3.0 to stable")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.promote("v0.3.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already points at v0.3.0", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 1)

    def test_only_a_published_release(self):
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        r = self.promote("v0.4.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertRefused(r, "v0.4.0 is not published yet", self.head())
        self.git(self.dev, "remote", "remove", "public")
        r = self.promote("v0.3.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertRefused(r, "No remote 'public' for the public repo",
                           self.head())
        self.assertEqual(self.fast_lane_tags(), {})

    def assertRefused(self, r, needle, head):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stderr)
        self.assertEqual(self.head(), head, "a refusal commits nothing")
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.2.0", "beta": "v0.3.0"})

    def test_missing_tag(self):
        self.assertRefused(self.promote("v9.9.9"), "No tag v9.9.9",
                           self.head())

    def test_not_a_release_or_not_a_channel(self):
        h = self.head()
        self.assertRefused(self.promote("v0.3.0-rc1"), "A release is vX.Y.Z",
                           h)
        self.assertRefused(self.promote("v0.3.0", "latest"),
                           "latest is always the newest", h)
        self.assertRefused(self.promote("v0.3.0", "nightly"),
                           "Channel must be stable or beta", h)
        self.assertRefused(self.promote(), "usage", h)

    def test_not_on_main(self):
        self.git(self.dev, "checkout", "-q", "-b", "feature")
        self.assertRefused(self.promote("v0.3.0"), "Promote from main",
                           self.head())

    def test_dirty_channels_json(self):
        (self.dev / "channels.json").write_text(_channels_json("v0.3.0"))
        self.assertRefused(self.promote("v0.3.0"), "uncommitted changes",
                           self.head())

    def test_backwards_asks_first(self):
        h = self.head()
        self.assertRefused(self.promote("v0.1.0"), "Nothing changed", h)
        self.assertRefused(self.promote("v0.1.0", stdin="n\n"),
                           "Nothing changed", h)
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.origin_channels()["stable"], "v0.1.0")

    def test_a_rollback_states_itself_in_the_fast_lane_tag(self):
        """TJ-5655: the publisher's gate refuses to copy a channels.json
        that moves a channel backwards unless the fast-lane tag's message
        states it, one line `rollback <channel> <from> → <to>`."""
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        commit, message = self.only_lane_tag()
        self.assertEqual(commit, self.git(self.dev, "rev-parse", "origin/main"))
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\n"
                                  "rollback stable v0.2.0 → v0.1.0")
        self.assertIn("    rollback stable v0.2.0 → v0.1.0", r.stdout)

    def test_both_channels_moved_back_are_both_stated(self):
        # origin's file names older releases for both channels than the
        # public file (the publisher has not copied it yet): a promote
        # run again asks for the fast lane, with a line for each.
        self.set_channels(_channels_json("v0.1.0", "v0.1.0"))
        r = self.promote("v0.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already points at v0.1.0", r.stdout)
        _commit, message = self.only_lane_tag()
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\n"
                                  "rollback stable v0.2.0 → v0.1.0\n"
                                  "rollback beta v0.3.0 → v0.1.0")

    def test_a_rollback_is_stated_against_the_file_the_publisher_will_have(self):
        """The `from` is the release the public file names when the
        publisher reaches the tag: it takes the waiting tags first, in
        order (TJ-5659). Stated against the public file as it is now, the
        second tag below asked for no line, and the publisher, which copies
        the first tag's v0.4.0 before it, refused it."""
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        self.release("v0.4.0")
        r = self.promote("v0.4.0", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Back from v0.4.0 to v0.3.0 on origin: the waiting v0.4.0 comes first.
        r = self.promote("v0.3.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.git(self.dev, "rev-parse", "origin/main")
        message, = [m for commit, m in self.fast_lane_tags().values() if commit == c]
        self.assertEqual(message, "tjs channels: stable → v0.3.0\n\n"
                                  "rollback stable v0.4.0 → v0.3.0")
        self.assertIn("It takes the waiting tag(s) channels-", r.stdout)
        # Back to v0.1.0: from v0.3.0, the second tag's, once both are taken.
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.git(self.dev, "rev-parse", "origin/main")
        message, = [m for commit, m in self.fast_lane_tags().values() if commit == c]
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\n"
                                  "rollback stable v0.3.0 → v0.1.0")
        # The publisher takes all three, in order, and refuses none.
        self.assertEqual(sorted(self.kit_run().values()), ["published"] * 3)
        self.assertEqual(self.public_channels(), self.origin_channels())
        self.assertEqual(self.public_channels(), {"stable": "v0.1.0", "beta": "v0.4.0"})
        # Run again: nothing waits, the public repo says it.
        r = self.promote("v0.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stable points at v0.1.0 on the public repo", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 3)

    def test_a_waiting_tag_the_publisher_refuses_is_said_and_superseded(self):
        """TJ-5659, the backlog's repro: a rollback's fast-lane tag made
        before TJ-5655 (no `rollback` line) waits, refused on every run;
        promote.sh said it was waiting for the publisher. It names the
        refusal and makes a newer tag that states the move, which the
        publisher takes and which supersedes the old one."""
        self.set_channels(_channels_json("v0.1.0", "v0.3.0"))
        old = "channels-20260101T000000Z"
        self.git(self.dev, "tag", "-a", old, "origin/main", "-m", "tjs channels: stable → v0.1.0")
        self.git(self.dev, "push", "-q", "origin", old)
        self.assertEqual(self.kit_run(), {old: "refused"})
        r = self.promote("v0.1.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertNotIn("is waiting for the publisher", said)
        self.assertIn("The publisher refuses these fast-lane tags (" + old + " names this "
                      "commit)", said)
        self.assertIn(f"{old}: it states no rollback line; the publisher needs rollback "
                      f"stable v0.2.0 → v0.1.0", said)
        self.assertIn("This tag supersedes the refused one(s) above once it publishes", said)
        lane = self.fast_lane_tags()
        self.assertEqual(len(lane), 2)
        (name, (_c, message)), = [(n, v) for n, v in lane.items() if n != old]
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\n"
                                  "rollback stable v0.2.0 → v0.1.0")
        self.assertEqual(self.kit_run(), {old: "superseded", name: "published"})
        self.assertEqual(self.public_channels()["stable"], "v0.1.0")
        # A stated move that no longer matches the public file is refused too
        # (named after the tag just published, as the clock names them).
        self.set_channels(_channels_json("v0.2.0", "v0.3.0"))
        time.sleep(1)
        stale = datetime.now(timezone.utc).strftime("channels-%Y%m%dT%H%M%SZ")
        self.git(self.dev, "tag", "-a", stale, "origin/main", "-m",
                 "tjs channels: stable → v0.2.0\n\nrollback stable v0.3.0 → v0.2.0")
        self.git(self.dev, "push", "-q", "origin", stale)
        r = self.promote("v0.2.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"{stale}: it states rollback stable v0.3.0 → v0.2.0; the publisher "
                      f"needs no rollback line", " ".join(r.stdout.split()))
        took = self.kit_run()
        self.assertEqual(sorted(took.values()), ["published", "superseded"], took)
        self.assertEqual(self.public_channels()["stable"], "v0.2.0")

    def test_an_older_forward_tag_still_waiting_is_superseded(self):
        """TJ-5659: rolled back to what the public file already names,
        while the forward move's tag still waits. promote.sh said the
        channel pointed at the release on the public repo and made no tag;
        the publisher then copied the waiting tag, moving the channel to
        the release just rolled back."""
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        self.release("v0.4.0")
        r = self.promote("v0.4.0", "beta", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        forward, = self.fast_lane_tags()
        r = self.promote("v0.3.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(), self.public_channels())
        said = " ".join(r.stdout.split())
        self.assertNotIn("points at v0.3.0 on the public repo", said)
        self.assertIn(f"The public repo's channels.json names v0.3.0 for beta now, but the "
                      f"publisher would still apply the waiting fast-lane tag(s) {forward} on "
                      f"its next run (beta → v0.4.0), unless a newer tag supersedes them.", said)
        lane = self.fast_lane_tags()
        self.assertEqual(len(lane), 2)
        (name, (_c, message)), = [(n, v) for n, v in lane.items() if n != forward]
        self.assertEqual(message, "tjs channels: beta → v0.3.0\n\n"
                                  "rollback beta v0.4.0 → v0.3.0")
        self.assertEqual(self.kit_run(), {forward: "published", name: "published"})
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})
        r = self.promote("v0.3.0", "beta")
        self.assertIn("beta points at v0.3.0 on the public repo", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)

    def test_a_waiting_tag_the_publisher_blocks_moves_nothing(self):
        """TJ-5659 (review E1): a waiting tag that names a release the public
        repo does not have is blocked for good by the publisher's gate (a
        hit), as is one that names no commit; neither moves the channel.
        promote.sh took the first as applied and stated a move back from its
        release, which the gate then refused."""
        # Never published, and older than v0.4.0, published below: no
        # release waits (the publisher passes over it for good; TJ-5666).
        self.git(self.dev, "tag", "-a", "v0.3.5", "-m", "taxjson v0.3.5")
        self.git(self.dev, "push", "-q", "origin", "v0.3.5")
        self.set_channels(_channels_json("v0.2.0", "v0.3.5"))
        unpublished = "channels-20200101T000000Z"
        self.hand_tag(unpublished, "tjs channels: beta → v0.3.5")
        tree = "channels-20200102T000000Z"
        self.hand_tag(tree, "tjs channels: a tree", target="origin/main^{tree}")
        self.set_channels(_channels_json("v0.2.0", "v0.3.0"))
        self.release("v0.4.0")
        r = self.promote("v0.4.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn("The publisher blocks these fast-lane tags for good", said)
        self.assertIn(f"{unpublished}: it names v0.3.5, which the public repo does not have",
                      said)
        self.assertIn(f"{tree}: it names no commit", said)
        self.assertNotIn("It takes the waiting tag(s)", said)
        lane = self.fast_lane_tags()
        (name, (_c, message)), = [(n, v) for n, v in lane.items()
                                  if n not in (unpublished, tree)]
        self.assertEqual(message, "tjs channels: beta → v0.4.0")
        self.assertEqual(self.kit_run(), {unpublished: "blocked", tree: "blocked",
                                          name: "published"})
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.4.0"})

    def test_two_tags_of_one_second_are_told_apart_by_their_file(self):
        """TJ-5659 (review E2): a tag counts as published when an "Update
        channels" commit carries its date and its channels.json. By the date
        alone, a waiting tag of the second a published one was made in
        counted as published, so a rollback to the published one's release
        said the channel pointed at it, and the publisher then copied the
        waiting tag."""
        self.release("v0.4.0")
        self.release("v0.5.0")
        r = self.promote("v0.4.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first, = self.fast_lane_tags()
        self.assertEqual(self.kit_run(), {first: "published"})
        date = self.git(self.dev, "for-each-ref", "--format=%(taggerdate:raw)",
                        f"refs/tags/{first}").split()[0]
        self.set_channels(_channels_json("v0.2.0", "v0.5.0"))
        second = (datetime.strptime(first, "channels-%Y%m%dT%H%M%SZ")
                  + timedelta(seconds=1)).strftime("channels-%Y%m%dT%H%M%SZ")
        self.hand_tag(second, "tjs channels: beta → v0.5.0", date=f"{date} +0000")
        time.sleep(1.1)         # (the clock past the second's name: no tag named after now)
        r = self.promote("v0.4.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertNotIn("points at v0.4.0 on the public repo", said)
        self.assertIn(f"would still apply the waiting fast-lane tag(s) {second} on its next "
                      f"run (beta → v0.5.0)", said)
        (name, (_c, message)), = [(n, v) for n, v in self.fast_lane_tags().items()
                                  if n not in (first, second)]
        self.assertEqual(message, "tjs channels: beta → v0.4.0\n\n"
                                  "rollback beta v0.5.0 → v0.4.0")
        self.assertEqual(self.kit_run(), {second: "published", name: "published"})
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.4.0"})

    def test_a_refused_tag_left_waiting_gets_a_tag_that_changes_nothing(self):
        """TJ-5659 (review P3-1): the public file already origin's, a refused
        tag still waits, retried on every run; promote.sh said the channel
        pointed at the release and made no tag. It makes one on the commit:
        the publisher finds nothing to change in it, which supersedes the
        refused tag."""
        self.set_channels(_channels_json("v0.1.0", "v0.3.0"))
        old = "channels-20200101T000000Z"
        self.hand_tag(old, "tjs channels: stable → v0.1.0")
        self.assertEqual(self.kit_run(), {old: "refused"})
        self.set_channels(_channels_json("v0.2.0", "v0.3.0"))
        r = self.promote("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn("stable points at v0.2.0 on the public repo", said)
        self.assertIn(f"{old}: it states no rollback line; the publisher needs rollback "
                      f"stable v0.2.0 → v0.1.0", said)
        (name, (_c, message)), = [(n, v) for n, v in self.fast_lane_tags().items()
                                  if n != old]
        self.assertEqual(message, "tjs channels: stable → v0.2.0")
        self.assertIn(f"made the fast-lane tag {name} for stable → v0.2.0: the publisher "
                      f"finds nothing to change in it, so the refused tag(s) above are "
                      f"superseded", said)
        self.assertEqual(self.kit_run(), {old: "superseded", name: "nothing"})
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})
        # Run again: nothing waits; no tag.
        r = self.promote("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("refuses", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)

    def test_a_tag_the_publisher_would_block_is_refused_before_landing(self):
        """TJ-5659 (review P3-2): the fast-lane tag's own checks ran after
        the promote had landed, so main moved and no tag asked the publisher
        for it. They now refuse before anything is asked or committed."""
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        # beta names a release the public repo does not have: the gate would
        # block the file whatever stable names.
        self.git(self.dev, "tag", "-a", "v0.5.0", "-m", "taxjson v0.5.0")
        self.git(self.dev, "push", "-q", "origin", "v0.5.0")
        self.set_channels(_channels_json("v0.2.0", "v0.5.0"))
        self.release("v0.4.0")
        head = self.origin_main()
        r = self.promote("v0.4.0", env=ci)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ The new channels.json names v0.5.0, which the public repo does not "
                      "have: the publisher would block the fast-lane tag for good — nothing "
                      "changed.", r.stderr)
        self.assertEqual(self.origin_main(), head)
        self.assertEqual(self.fast_lane_tags(), {})

    LANE_NAME = re.compile(r"channels-[0-9]{8}T[0-9]{6}Z")

    def promote_past(self, late):
        """A promote (stable -> v0.4.0) with the fast-lane tag `late` on
        origin, named after now: it lands, and its tag is the name after
        `late` (its 14 digits plus one), said, in the pre-push hook's
        pattern, which the publisher takes after `late`. The new tag."""
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        self.release("v0.4.0")
        self.hand_tag(late, "tjs channels: a clock ahead")
        r = self.promote("v0.4.0", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (after, _), = [(n, v) for n, v in self.fast_lane_tags().items() if n != late]
        self.assertTrue(self.LANE_NAME.fullmatch(after), after)
        self.assertEqual(sorted([after, late]), [late, after], "named after the late tag")
        self.assertEqual(r.stderr.count("⚠ The fast-lane tag"), 1, r.stderr)
        self.assertIn(f"⚠ The fast-lane tag {late} on origin is named after now (channels-",
                      r.stderr)
        self.assertIn("this machine's clock is behind, or that tag's name is wrong (a tag on "
                      "origin is never deleted: the pre-push hook refuses it). The publisher "
                      f"takes the tags in name order, so the new tag is named after it, {after}, "
                      "and is taken after it.", r.stderr)
        self.assertEqual(self.kit_run()[after], "published")
        self.assertEqual(self.public_channels(), {"stable": "v0.4.0", "beta": "v0.4.0"})
        return after

    def test_a_tag_named_after_now_gets_a_newer_tag_after_it(self):
        """TJ-5730: a fast-lane tag on origin named after now (a clock
        ahead, or a name typed wrong). The publisher takes the tags in name
        order, so a tag named now would be taken first, and that one's file
        put back after it. The promote was refused, saying to delete that
        tag from origin, which the pre-push hook refuses; the new tag is now
        named after it, and the publisher takes it last."""
        late = "channels-20991231T235959Z"
        after = self.promote_past(late)
        self.assertEqual(after, "channels-20991231T235960Z")
        # The next promote is named after both.
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        r = self.promote("v0.4.0", "beta", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.fast_lane_tags()), [late, after])
        r = self.promote("v0.2.0", stdin="y\n", env=ci)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.fast_lane_tags()), [late, after, "channels-20991231T235961Z"])

    # A late tag whose name is no real time (the hook takes any 8 + 6
    # digits): a name after it all the same (review P2: by the calendar there
    # was none, found only after the promote had landed, so main moved with
    # no tag; and year 9999's next second by the calendar, nine digits before
    # the T, sorted before it and the hook refused it).
    def test_a_late_tag_of_month_13_gets_a_tag_after_it(self):
        self.assertEqual(self.promote_past("channels-20261305T120000Z"),  # pii-ok: a tag name
                         "channels-20261305T120001Z")  # pii-ok: a tag name, month 13

    def test_a_late_tag_of_hour_25_gets_a_tag_after_it(self):
        self.assertEqual(self.promote_past("channels-20261231T250000Z"),
                         "channels-20261231T250001Z")

    def test_a_late_tag_of_year_9999_gets_a_tag_after_it(self):
        self.assertEqual(self.promote_past("channels-99991231T235959Z"),
                         "channels-99991231T235960Z")

    def test_a_late_tag_with_no_name_after_it_is_refused_before_landing(self):
        ci = {"TAXJSON_PROMOTE_IGNORE_CI": "1"}
        self.release("v0.4.0")
        late = "channels-99999999T999999Z"
        self.hand_tag(late, "tjs channels: the last name")
        head = self.origin_main()
        r = self.promote("v0.4.0", env=ci)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"✗ The fast-lane tag {late} on origin is named after now (channels-", r.stderr)
        self.assertIn("and no fast-lane tag (channels-YYYYMMDDTHHMMSSZ) is named after it: the "
                      "publisher takes the tags in name order and would take a new one before it, "
                      "and a tag on origin is never deleted (the pre-push hook refuses it) — "
                      "nothing changed.", r.stderr)
        self.assertEqual(self.origin_main(), head, "nothing landed")
        self.assertEqual(list(self.fast_lane_tags()), [late])

    def test_a_file_with_other_channels_than_the_public_one_is_refused_before_landing(self):
        """The review of 2026-12-09 (P2): with main set by hand to stable
        alone, promote.sh landed a one-key channels.json and tagged it; the
        publisher's gate (channel_check) wants exactly the public file's
        channels, so the tag would wait for good, and every later promote
        writes the same shape. Refused before anything lands; the model of
        the kit refuses such a tag too."""
        self.set_channels('{\n  "stable": "v0.2.0"\n}\n')
        head = self.origin_main()
        r = self.promote("v0.3.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("The new channels.json names a release for stable, and the public channels.json for "
                      "beta and stable: the publisher's fast lane copies only a file with exactly the public "
                      "file's channels (its gate's channel_check), so the fast-lane tag would wait for good, "
                      "never published — nothing changed.", " ".join(r.stderr.split()))
        self.assertIn("To go on: give main's channels.json a release for beta, by hand (scripts/land.sh), "
                      "then promote again.", " ".join(r.stderr.split()))
        self.assertEqual(self.origin_main(), head)
        self.assertEqual(self.fast_lane_tags(), {})
        self.hand_tag("channels-20200101T000000Z", "tjs channels: stable → v0.2.0")
        self.assertEqual(self.kit_run(), {"channels-20200101T000000Z": "refused"})

    def test_a_waiting_tag_with_other_channels_is_forecast_refused(self):
        """Backlog TJ-5882: a fast-lane tag waiting on origin whose file names
        other channels than the public one (made by hand, or by a promote
        before lane_guards refused that shape) is refused by the publisher on
        every run, its rollback lines matched or not. The forecast read it as
        one that publishes: its stable-only file became the "public file
        then", so a rollback looked like a move forward (held to the forward
        checks) and its own tag stated no move back, refused in turn. Now the
        forecast refuses it too: the rollback states its move back from the
        public file, publishes, and supersedes the waiting tag."""
        self.set_channels('{\n  "stable": "v0.1.0"\n}\n')
        old = "channels-20200101T000000Z"
        self.hand_tag(old, "tjs channels: stable → v0.1.0\n\nrollback stable v0.2.0 → v0.1.0")
        self.set_channels(_channels_json("v0.2.0", "v0.3.0"))
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn("The publisher refuses these fast-lane tags: each waits, tried again on every run, until a "
                      f"newer one publishes or finds nothing to change: {old}: it names a release for stable, and "
                      "the public file it will have then for beta and stable: the publisher copies only a file "
                      "with exactly the public file's channels (its gate's channel_check)", said)
        # (no forward check of beta's v0.3.0, which the stable-only file left
        # unnamed; the waiting tag taken first by no one)
        self.assertNotIn("The fast-lane tag moves", said)
        self.assertNotIn(f"It takes the waiting tag(s) {old}", said)
        (name, (_c, message)), = [(n, v) for n, v in self.fast_lane_tags().items() if n != old]
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\nrollback stable v0.2.0 → v0.1.0")
        self.assertEqual(self.kit_run(), {old: "superseded", name: "published"})
        self.assertEqual(self.public_channels(), {"stable": "v0.1.0", "beta": "v0.3.0"})

    def test_a_waiting_tag_with_a_third_key_is_forecast_refused(self):
        """The review of 2026-12-10: the gate compares every key of the file
        (its `want`), and the forecast read only stable and beta, so a tag
        whose file had a third key beside them was forecast as publishing.
        It is forecast refused, as the tests' model of the kit refuses it."""
        old = "channels-20200101T000000Z"
        self.set_channels('{\n  "stable": "v0.1.0",\n  "beta": "v0.3.0",\n  "nightly": "v0.3.0"\n}\n')
        self.hand_tag(old, "tjs channels: stable → v0.1.0\n\nrollback stable v0.2.0 → v0.1.0")
        self.set_channels(_channels_json("v0.2.0", "v0.3.0"))
        r = self.promote("v0.1.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn(f"{old}: it names a release for beta, nightly and stable, and the public file it will have "
                      "then for beta and stable: the publisher copies only a file with exactly the public file's "
                      "channels", said)
        (name, (_c, message)), = [(n, v) for n, v in self.fast_lane_tags().items() if n != old]
        self.assertEqual(message, "tjs channels: stable → v0.1.0\n\nrollback stable v0.2.0 → v0.1.0")
        self.assertEqual(self.kit_run(), {old: "superseded", name: "published"})
        self.assertEqual(self.public_channels(), {"stable": "v0.1.0", "beta": "v0.3.0"})

    def test_a_file_with_more_channels_than_the_public_one_is_told_to_drop_them(self):
        """The third review of 2026-12-09: the refusal's advice, to give main
        a release for each of the public file's channels, pointed the wrong
        way when main names a channel the public file lacks; the fast lane
        never adds one."""
        self.public_commit('{\n  "stable": "v0.2.0"\n}\n', "channels.json by hand")
        head = self.origin_main()
        r = self.promote("v0.3.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stderr.split())
        self.assertIn("The new channels.json names a release for beta and stable, and the public channels.json "
                      "for stable: the publisher's fast lane copies only a file with exactly the public file's "
                      "channels (its gate's channel_check), so the fast-lane tag would wait for good, never "
                      "published — nothing changed. To go on: take beta out of main's channels.json (the public "
                      "file names no beta, and the fast lane copies no file that adds a channel), by hand "
                      "(scripts/land.sh), then promote again.", said)
        self.assertNotIn("give main's channels.json a release", said)
        self.assertEqual(self.origin_main(), head)
        self.assertEqual(self.fast_lane_tags(), {})

    def public_commit(self, text, message):
        """A commit on the public main whose channels.json is `text`."""
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        index = {"GIT_INDEX_FILE": str(self.d / "kit-index")}
        _git_env(self.dev, "read-tree", "FETCH_HEAD", env=index)
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.dev, env=GIT_ENV,
                              input=text, text=True, capture_output=True, check=True).stdout.strip()
        _git_env(self.dev, "update-index", "--add", "--cacheinfo", f"100644,{blob},channels.json", env=index)
        tree = _git_env(self.dev, "write-tree", env=index)
        (self.d / "kit-index").unlink()
        commit = _git_env(self.dev, "commit-tree", tree, "-p", "FETCH_HEAD", "-m", message)
        self.publish(f"{commit}:refs/heads/main")
        return commit

    def public_release_commit(self, version, beta):
        """A "Release vX.Y.Z" commit on the public main whose channels.json
        names `beta` for beta: what a publisher older than kit-v15 pushed."""
        return self.public_commit(_channels_json("v0.2.0", beta), f"Release {version}")

    def gh_api_paths(self):
        """The paths of the gh api calls the stub has answered so far."""
        log = self.d / "gh.log"
        calls = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [c[1] for c in calls if c[0] == "api"]

    def test_a_release_publish_that_moved_a_channel_trips_the_promote(self):
        """The owner's word is that the publisher runs kit-v15 or later
        (B-019: a release keeps the public channels.json); a public "Release
        vX.Y.Z" commit after v4.0.2 that changed channels.json against its
        parent is evidence it does not: the promote refuses before anything
        lands, naming the kit's update, and before it waits for any gate
        (backlog TJ-5884: it was read after ci_gate and live_gate, which can
        wait an hour or two). v4.0.2's own (it put beta back, TJ-5666) trips
        nothing."""
        self.public_release_commit("v4.0.2", "v0.1.0")
        r = self.promote("v0.3.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        head = self.origin_main()
        bad = self.public_release_commit("v4.0.3", "v0.2.0")
        r = self.promote("v0.3.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"The public repo's Release v4.0.3 commit ({bad[:9]}) changed channels.json against "
                      "the commit before it: the publisher ran a publish kit older than kit-v15", " ".join(r.stderr.split()))
        self.assertIn("Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its "
                      "publisher step); then set TRIPWIRE_AFTER=v4.0.3 in scripts/release-versions.sh", " ".join(r.stderr.split()))
        self.assertEqual(self.origin_main(), head)
        # A forward move to a release the channel does not name yet: refused
        # before ci_gate or live_gate asks GitHub (both would pass here, and
        # the tripwire then refused only after them: TJ-5884).
        self.release("v0.4.0")
        asked = len(self.gh_api_paths())
        r = self.promote("v0.4.0", "beta")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stderr.split())
        self.assertIn(f"The public repo's Release v4.0.3 commit ({bad[:9]}) changed channels.json against "
                      "the commit before it", said)
        self.assertIn("this promote's move (stable → v0.3.0, beta → v0.4.0) could be undone the same way — nothing "
                      "changed.", said)
        self.assertNotIn("GitHub CI", said)
        self.assertEqual(self.gh_api_paths()[asked:], [], "refused before ci_gate or live_gate asks GitHub")
        self.assertEqual(self.origin_main(), head)

    def test_a_rollback_goes_on_past_the_tripwire_with_a_warning(self):
        """The owner's ruling (the third review of 2026-12-09): once the
        tripwire has fired, a rollback, a promote that moves no channel
        forward on the public repo, still goes on (a bad release is rolled
        back whatever the publisher runs), with a WARNING naming the
        tripwire and the kit's update, said once; a forward promote stays
        refused."""
        self.public_release_commit("v4.0.2", "v0.1.0")
        bad = self.public_release_commit("v4.0.3", "v0.3.0")
        r = self.promote("v0.2.0", "beta", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = " ".join(r.stderr.split())
        self.assertIn("⚠ WARNING: the tripwire fired (kit_tripwire, TRIPWIRE_AFTER=v4.0.2 in scripts/release-versions.sh): "
                      f"the public repo's Release v4.0.3 commit ({bad[:9]}) changed channels.json against the "
                      "commit before it", said)
        self.assertIn("This promote moves no channel forward on the public repo (a rollback), so it goes on, but "
                      "a later release's publish could undo it the same way", said)
        self.assertIn("Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its "
                      "publisher step); then set TRIPWIRE_AFTER=v4.0.3 in scripts/release-versions.sh", said)
        self.assertEqual(said.count("the tripwire fired"), 1, "said once")
        self.assertEqual(self.origin_channels(), {"stable": "v0.2.0", "beta": "v0.2.0"})
        name, (_commit, message) = next(iter(self.fast_lane_tags().items()))
        self.assertEqual(message, "tjs channels: beta → v0.2.0\n\nrollback beta v0.3.0 → v0.2.0")
        self.assertEqual(self.kit_run(), {name: "published"})
        # A forward promote stays refused, before anything lands.
        head = self.origin_main()
        r = self.promote("v0.3.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stderr.split())
        self.assertIn(f"The public repo's Release v4.0.3 commit ({bad[:9]}) changed channels.json against the "
                      "commit before it", said)
        self.assertIn("this promote's move (beta → v0.3.0) could be undone the same way — nothing changed.", said)
        self.assertNotIn("WARNING: the tripwire fired", said)
        self.assertEqual(self.origin_main(), head)

    # ---- a release waiting for the publisher (backlog TJ-5666: fixed at its
    # cause by the publish kit's B-019, kit-v15; promote.sh's guard retired)
    def kit_release(self, tag):
        """The publisher's publish of release `tag`, as KIT_REVISION makes it
        (a copy, never imported; kit-v17: publisher/publish.py
        Project.release_tree, Project.publish; gate/gate.py lane_keeps,
        lane_check, lane_history): "incomplete", nothing pushed, when the
        tag's own channels.json is no copy the fast lane knows
        (`_kit_lane_check`); else "published": a commit of the tag's tree
        with channels.json as the public main has it, on the public main,
        and the tag."""
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        base = self.git(self.dev, "rev-parse", "FETCH_HEAD")
        if not _kit_lane_check(self.dev, f"{tag}^{{commit}}", base, GIT_ENV):
            return "incomplete"
        index = {"GIT_INDEX_FILE": str(self.d / "kit-index")}
        _git_env(self.dev, "read-tree", f"{tag}^{{tree}}", env=index)
        kept = _kit_entry(self.dev, base, GIT_ENV)
        if kept:
            _git_env(self.dev, "update-index", "--add", "--cacheinfo", f"{kept[0]},{kept[1]},channels.json",
                     env=index)
        elif _kit_lane_history(self.dev, base, GIT_ENV):
            _git_env(self.dev, "rm", "--cached", "-q", "--ignore-unmatch", "--", "channels.json", env=index)
        tree = _git_env(self.dev, "write-tree", env=index)
        (self.d / "kit-index").unlink()
        commit = _git_env(self.dev, "commit-tree", tree, "-p", base, "-m", f"Release {tag}")
        self.publish(f"{commit}:refs/heads/main", tag)
        return "published"

    def wait_release(self, tag, target="HEAD"):
        """Release `tag` on `target`, pushed to origin, not yet published."""
        self.git(self.dev, "tag", "-a", tag, target, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", tag)

    def test_a_waiting_release_holds_no_promote_and_its_publish_keeps_the_channel(self):
        """TJ-5666: v0.5.0, tagged while channels.json named beta v0.3.0,
        waits for the publisher. Promoted, beta → v0.4.0 went out on the
        fast lane, then v0.5.0 published from its tag's tree and put beta
        back to v0.3.0, nothing said (2026-12-04). Since kit-v15 the publish
        keeps the public copy: the promote goes through, and the release
        publishes without moving the channel."""
        self.release("v0.4.0")
        self.wait_release("v0.5.0")
        r = self.promote("v0.4.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("v0.5.0", r.stdout + r.stderr)
        self.assertEqual(sorted(self.kit_run().values()), ["published"])
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.4.0"})
        self.assertEqual(self.kit_release("v0.5.0"), "published")
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.4.0"})
        self.assertIn('"beta": "v0.3.0"', self.git(self.dev, "show", "v0.5.0:channels.json"))

    def test_a_rollback_while_a_fix_waits_goes_through(self):
        """TJ-5863: a rollback waited for a release cut before it (the fix)
        to publish or be cancelled (`release_guard`, retired): its publish
        would have undone the rollback. Now the rollback lands at once, and
        the fix publishes with the rolled-back public file."""
        self.set_channels(_channels_json("v0.3.0", "v0.3.0"))
        self.publish("main")
        self.wait_release("v0.3.1")                       # the fix, cut before the rollback
        r = self.promote("v0.2.0", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("v0.3.1", r.stdout + r.stderr)
        self.assertEqual(self.origin_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})
        self.assertEqual(sorted(self.kit_run().values()), ["published"])
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})
        self.assertEqual(self.kit_release("v0.3.1"), "published")
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"},
                         "a channel is never moved back up by a release's publish")

    def test_the_hook_lets_a_cancel_delete_only_a_release_tag_not_published(self):
        """The pre-push hook lets scripts/release.sh --cancel delete a
        release tag the public repo does not have (a published one never),
        and no delete by hand."""
        self.wait_release("v0.3.1")
        hooked = ["git", "-c", f"core.hooksPath={self.dev / 'scripts' / 'hooks'}", "push", "-q", "origin"]

        def delete(tag, **env):
            return subprocess.run(hooked + [f":refs/tags/{tag}"], cwd=self.dev, capture_output=True,
                                  text=True, env=dict(GIT_ENV, PATH=self.path, **env))

        r = delete("v0.3.1")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("v0.3.1: deleting a release tag — cancel a release with scripts/release.sh "
                      "v0.3.1 --cancel", r.stderr)
        r = delete("v0.3.0", TAXJSON_RELEASE_CANCEL="v0.3.0")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("v0.3.0: deleting a tag — a published release is never deleted", r.stderr)
        r = delete("v0.3.1", TAXJSON_RELEASE_CANCEL="v0.3.1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("v0.3.1", self.git(self.dev, "ls-remote", "--tags", "origin"))

    def test_a_release_cut_before_the_move_publishes_without_undoing_it(self):
        """The cut tags the version commit, which may come before a promote
        landed since. Run again with the channel on the public repo, the
        promote says it points there and makes no tag; the release then
        publishes with the public file."""
        self.release("v0.4.0")
        r = self.promote("v0.4.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.kit_run().values()), ["published"])
        self.wait_release("v0.5.0", "origin/main~1")      # its file names beta v0.3.0
        r = self.promote("v0.4.0", "beta")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("beta points at v0.4.0 on the public repo", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 1)
        self.assertEqual(self.kit_release("v0.5.0"), "published")
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.4.0"})

    def test_a_release_whose_channels_copy_the_fast_lane_never_knew_waits(self):
        """The kit's own refusal (B-019), as this model holds it: a release
        whose channels.json is no copy the fast lane knows (a hand edit
        landed with no fast-lane tag) is not published; a fast-lane tag of
        that copy lets it through, with the public file kept."""
        self.set_channels(_channels_json("v0.2.0", "v0.2.0"))   # by hand, never fast-laned
        self.wait_release("v0.5.0", "origin/main")
        self.assertEqual(self.kit_release("v0.5.0"), "incomplete")
        self.assertNotIn("v0.5.0", self.public_tags())
        self.hand_tag("channels-20200101T000000Z", "tjs channels: beta → v0.2.0\n\nrollback beta "
                      "v0.3.0 → v0.2.0", target="v0.5.0^{commit}")
        self.assertEqual(self.kit_release("v0.5.0"), "published")
        self.assertEqual(self.public_channels(), {"stable": "v0.2.0", "beta": "v0.3.0"})

    def test_no_prepared_or_cancelled_version_is_said_by_a_promote(self):
        """A version commit on main with no tag yet (prepared, not cut), and
        a version cancelled whose version lines still name it on main: the
        promote says nothing of either (it said the first, and that its cut
        would refuse, while TJ-5666's guard stood)."""
        self.release("v0.4.0")
        for version in ("0.4.0", "0.5.0"):
            (self.dev / "pyproject.toml").write_text(f'version = "{version}"\n')
            self.git(self.dev, "add", "pyproject.toml")
            self.git(self.dev, "commit", "-q", "-m", f"release v{version}")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.promote("v0.4.0", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("v0.5.0", r.stdout + r.stderr)
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(cl.replace(
            "## Unreleased\n", "## Unreleased\n\n## v0.5.0 (cancelled)\n\nNot released.\n", 1))
        self.git(self.dev, "commit", "-q", "-am", "Cancel v0.5.0")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.release("v0.4.1")
        r = self.promote("v0.4.1", "beta", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("v0.5.0", r.stdout + r.stderr)


class TestTheCutAndTheChannels(_ReleaseRepo):
    """The cut and channels.json since the publish kit's B-019 (kit-v15): a
    release publishes with the public repo's copy, so a promote landed since
    the version commit holds nothing back (TJ-5666's guard, `channels_held`
    and the take-back of a second prepare, retired); the cut refuses only a
    version commit whose copy the publisher's gate would refuse
    (`channels_known`), and says what the public file holds after the push
    (`channels_said`)."""

    def land_promote(self, stable, beta, subject, clone=None):
        """A promote landed on origin's main, from `clone` (else this one)."""
        where = clone or self.dev
        if clone:
            self.git(where, "pull", "-q", "origin", "main")
        (where / "channels.json").write_text(
            '{\n  "stable": "%s",\n  "beta": "%s"\n}\n' % (stable, beta))
        self.git(where, "commit", "-q", "-am", subject)
        self.git(where, "push", "-q", "origin", "main")
        return self.git(where, "rev-parse", "--short", "HEAD")

    def other_clone(self):
        other = self.d / "other"
        self.git(self.d, "clone", "-q", str(self.origin), str(other))
        return other

    def assertNothingPushed(self, r):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(self.origin_tags(), "nothing pushed")
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "", "no local tag left")

    # What the cut says of the channels once it has pushed the tag.
    KEPT = ("When v0.2.0 publishes, the public channels.json stays as the public repo has it (a release "
            "keeps the public copy; only the fast lane moves a channel): ")

    def test_a_promote_since_the_version_commit_holds_no_cut(self):
        """TJ-5666's guard is retired (kit-v15 keeps the public copy): a
        promote landed since the version commit no longer refuses the cut,
        and no second prepare is needed. The cut says what the public file
        holds, and that main names another release, which only the fast lane
        moves (TJ-5862: it said "stable stays" from the version commit's
        file)."""
        vc = self.prepared()
        self.ci()
        self.land_promote("v0.1.0", "v0.1.5", "Promote v0.1.5 to beta")
        r = self.prepare()                                 # nothing to make again
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is already prepared", r.stdout)
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)
        self.assertIn(self.KEPT + "stable v0.1.0, beta v0.1.0.\n  main's channels.json names v0.1.5 "
                      "for beta, the public one v0.1.0: a fast-lane tag moves it, not this release "
                      "(scripts/promote.sh v0.1.5 beta makes one, or says the one waiting).\n"
                      "stable stays v0.1.0 when v0.2.0 publishes;", r.stdout)

    def hand_edit(self, beta):
        """channels.json edited by hand on main and landed: no fast-lane
        tag carries the file (the public repo never had it)."""
        (self.dev / "channels.json").write_text(
            '{\n  "stable": "v0.1.0",\n  "beta": "%s"\n}\n' % beta)
        self.git(self.dev, "commit", "-q", "-am", "channels.json by hand")
        self.git(self.dev, "push", "-q", "origin", "main")

    def kit_knows(self, commit):
        """The publisher's gate (the tests' model of it) takes `commit`'s
        channels.json for a release."""
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        return _kit_lane_check(self.dev, commit, self.git(self.dev, "rev-parse", "FETCH_HEAD"), self.env)

    def lane_tag(self, name="channels-20200101T000000Z", target="origin/main"):
        """A fast-lane tag on origin, as promote.sh makes one for main."""
        self.git(self.dev, "tag", "-a", name, target, "-m", "tjs channels")
        self.git(self.dev, "push", "-q", "origin", name)

    def test_a_copy_the_fast_lane_never_knew_is_refused_at_the_prepare_and_the_cut(self):
        """B-019's gate refuses a release whose own channels.json is a copy
        the fast lane never knew: it would wait for good, its tag stranded.
        --prepare refuses main's (no version used: the review of 2026-12-09),
        naming the way out and what the fast-lane tag moves; the cut holds
        the version commit's to the same rule (`channels_known`)."""
        self.hand_edit("v0.1.5")
        self.assertFalse(self.kit_knows("origin/main"))
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn("main's channels.json, which the version commit of v0.2.0 would carry, is a copy the "
                      "publisher's fast lane never knew: not the public repo's, not one it had before, and no "
                      "fast-lane tag's on origin.", said)
        self.assertIn("— nothing changed.", said)
        self.assertIn("main has that file: make its fast-lane tag, scripts/promote.sh v0.1.0 (the channel is "
                      "there already, so it lands nothing and tags main; it moves beta v0.1.0 → v0.1.5 on the "
                      "public repo, once the publisher takes it), then prepare again: scripts/release.sh v0.2.0 "
                      "--prepare.", said)
        self.assertIn('version = "0.1.0"', self.origin_version())
        self.lane_tag()
        self.assertTrue(self.kit_knows("origin/main"))
        vc = self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)

    def test_a_copy_no_longer_on_main_names_a_cancel_and_the_next_version(self):
        """At the cut, a version commit whose copy the gate does not know
        and main no longer has. (Reached here by deleting the fast-lane tag
        that made it known, which the pre-push hook refuses outside a test.)"""
        self.hand_edit("v0.1.5")
        self.lane_tag()
        vc = self.prepared()
        self.ci()
        self.land_promote("v0.1.0", "v0.1.0", "Promote v0.1.0 to beta")
        self.git(self.dev, "push", "-q", "origin", ":refs/tags/channels-20200101T000000Z")
        self.git(self.dev, "tag", "-d", "channels-20200101T000000Z")
        self.assertFalse(self.kit_knows(vc))
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        said = " ".join(r.stdout.split())
        self.assertIn(f"the channels.json of the version commit {vc[:9]} of v0.2.0 is a copy the publisher's "
                      "fast lane never knew", said)
        self.assertIn("main's channels.json is another now: cancel the prepared v0.2.0 (scripts/release.sh "
                      "v0.2.0 --cancel), then prepare the next version on top of main: scripts/release.sh "
                      "v0.2.1 --prepare.", said)

    def test_a_copy_the_public_repo_had_before_is_known(self):
        """The public file moved on since the version commit (a fast-lane
        publish): the version commit's copy is one the public repo had, so
        the publisher takes the release, and the cut says the public file
        it keeps."""
        vc = self.prepared()
        self.ci()
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        index = {**self.env, "GIT_INDEX_FILE": str(self.d / "kit-index")}
        subprocess.run(["git", "read-tree", "FETCH_HEAD"], cwd=self.dev, env=index, check=True)
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.dev, env=self.env,
                              input='{"stable": "v0.1.0", "beta": "v0.1.5"}\n', text=True,
                              capture_output=True, check=True).stdout.strip()
        subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},channels.json"],
                       cwd=self.dev, env=index, check=True)
        tree = subprocess.run(["git", "write-tree"], cwd=self.dev, env=index, capture_output=True,
                              text=True, check=True).stdout.strip()
        moved = self.git(self.dev, "commit-tree", tree, "-p", "FETCH_HEAD", "-m", "Update channels")
        self.git(self.dev, "push", "-q", str(self.public), f"{moved}:refs/heads/main")
        self.assertTrue(self.kit_knows(vc))
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(self.KEPT + "stable v0.1.0, beta v0.1.5.\n", r.stdout)
        self.assertIn("stable stays v0.1.0 when v0.2.0 publishes;", r.stdout)

    def public_commit(self, text, message):
        """A commit on the public main whose channels.json is `text` (None:
        the file gone), as the publisher pushes one."""
        self.git(self.dev, "fetch", "-q", str(self.public), "main")
        index = {**self.env, "GIT_INDEX_FILE": str(self.d / "kit-index")}
        subprocess.run(["git", "read-tree", "FETCH_HEAD"], cwd=self.dev, env=index, check=True)
        if text is None:
            subprocess.run(["git", "update-index", "--force-remove", "channels.json"], cwd=self.dev, env=index,
                           check=True)
        else:
            blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.dev, env=self.env,
                                  input=text, text=True, capture_output=True, check=True).stdout.strip()
            subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},channels.json"],
                           cwd=self.dev, env=index, check=True)
        tree = subprocess.run(["git", "write-tree"], cwd=self.dev, env=index, capture_output=True,
                              text=True, check=True).stdout.strip()
        (self.d / "kit-index").unlink()
        commit = self.git(self.dev, "commit-tree", tree, "-p", "FETCH_HEAD", "-m", message)
        self.git(self.dev, "push", "-q", str(self.public), f"{commit}:refs/heads/main")
        return commit

    def test_a_release_publish_that_moved_a_channel_stops_the_cut(self):
        """Backlog TJ-5884: the cut ends by saying the public channels.json
        stays when the release publishes, which holds only while the
        publisher runs kit-v15 or later. It reads the tripwire's evidence
        (release-versions.sh kit_evidence, as promote.sh does) before it
        waits for GitHub CI or tags: a public "Release vX.Y.Z" publish after
        TRIPWIRE_AFTER that changed channels.json stops it, naming the kit's
        update; one that changed nothing, and v4.0.2's own, do not."""
        vc = self.prepared()
        self.ci()
        self.public_commit('{"stable": "v0.1.0", "beta": "v0.1.5"}\n', "Release v4.0.2")
        self.public_commit('{"stable": "v0.1.0", "beta": "v0.1.5"}\n', "Release v4.0.4")
        bad = self.public_commit('{"stable": "v0.1.0", "beta": "v0.1.0"}\n', "Release v4.0.3")
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        said = " ".join(r.stdout.split())
        self.assertIn(f"The public repo's Release v4.0.3 commit ({bad[:9]}) changed channels.json against the "
                      "commit before it: the publisher ran a publish kit older than kit-v15, whose release "
                      "publish copies its tag's channels.json over the public one (B-019; backlog TJ-5666), so "
                      "v0.2.0's publish could put back a channel the fast lane moved — nothing tagged or pushed. "
                      "Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its "
                      "publisher step); then set TRIPWIRE_AFTER=v4.0.3 in scripts/release-versions.sh, landed "
                      "with scripts/land.sh, so this publish is read as answered, and cut again: "
                      "scripts/release.sh v0.2.0.", said)
        self.assertEqual(self.ci_paths(), [], "refused before GitHub CI is asked")
        self.assertNotIn("stays", r.stdout)
        # Answered (TRIPWIRE_AFTER moved past it): the same cut tags.
        lib = self.dev / "scripts" / "release-versions.sh"
        lib.write_text(lib.read_text().replace("\nTRIPWIRE_AFTER=v4.0.2\n", "\nTRIPWIRE_AFTER=v4.0.4\n"))
        self.git(self.dev, "commit", "-q", "-am", "the tripwire answered")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)

    def test_a_first_publication_of_channels_json_is_no_evidence(self):
        """kit_evidence passes over a release publish that brings the file
        where the public main had none before it (its first publication: any
        kit brings one then), however late; a public main the cut cannot
        read stops it before it waits or tags (the review of 2026-12-10:
        neither was tested)."""
        vc = self.prepared()
        self.ci()
        start = self.git(self.dev, "show", "origin/main:channels.json") + "\n"
        self.public_commit(None, "Update channels")
        self.public_commit(start, "Release v4.0.3")
        # (its tags still read, which the cut's first check reads: the main
        # branch alone gone)
        main = self.git(self.d, "--git-dir", str(self.public), "rev-parse", "main")
        self.git(self.d, "--git-dir", str(self.public), "update-ref", "-d", "refs/heads/main")
        r = self.release("v0.2.0")
        self.assertNothingPushed(r)
        self.assertIn("could not read the public repo's main, to look for evidence that the publisher's kit is older "
                      "than kit-v15 (kit_evidence) — nothing tagged or pushed", r.stdout)
        self.assertEqual(self.ci_paths(), [], "refused before GitHub CI is asked")
        self.git(self.d, "--git-dir", str(self.public), "update-ref", "refs/heads/main", main)
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("changed channels.json against the commit before it", r.stdout)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)

    def test_a_copy_that_differs_only_in_its_mode_is_not_known(self):
        """The gate compares a copy by its mode and its object id (kit-v17:
        gate/gate.py copy_of): the public file made executable on main is
        another copy, and promote.sh makes no tag for it (it sees the same
        object), so the way out is the mode put back (the review of
        2026-12-09: it named a promote that tags nothing)."""
        (self.dev / "channels.json").chmod(0o755)
        self.git(self.dev, "commit", "-q", "-am", "channels.json executable")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.assertIn("100755 blob", self.git(self.dev, "ls-tree", "origin/main", "--", "channels.json"))
        self.assertFalse(self.kit_knows("origin/main"))
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn("is a copy the publisher's fast lane never knew", said)
        self.assertIn("main's channels.json is the public file with another mode (100755, the public one "
                      "100644), which no fast-lane tag carries (scripts/promote.sh sees the same object): put "
                      "the mode back, git update-index --chmod=-x channels.json, landed with scripts/land.sh, "
                      "then prepare again.", said)
        self.assertNotIn("scripts/promote.sh v", said)

    def test_no_file_is_a_copy_a_fast_lane_tag_can_carry(self):
        """A release without channels.json passes when a fast-lane tag's
        commit has none either (kit-v17: gate/gate.py lane_check, copy_of;
        the tag's copy is None for no file), and not before."""
        self.git(self.dev, "rm", "-q", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "no channels.json")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.assertFalse(self.kit_knows("origin/main"))
        self.assertEqual(self.prepare().returncode, 1)
        self.lane_tag()
        self.assertTrue(self.kit_knows("origin/main"))
        vc = self.prepared()
        self.ci()
        self.assertTrue(self.kit_knows(vc))
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_folder_in_the_files_place_is_refused(self):
        """A kept fast-lane path with a folder in the file's place: the gate
        refuses that release on every run (kit-v17: gate/gate.py
        kept_entries), even where "no file" is a copy it knows (here a
        fast-lane tag's commit without the file). The review of 2026-12-09."""
        self.git(self.dev, "rm", "-q", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "no channels.json")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.lane_tag()
        (self.dev / "channels.json").mkdir()
        (self.dev / "channels.json" / "a.txt").write_text("a folder\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "a folder where the file was")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("main's channels.json, which the version commit of v0.2.0 would carry, is a folder, "
                      "where the publisher keeps the public repo's channels.json (a fast-lane path): its gate "
                      "refuses that release on every run (kept_entries) — nothing changed.",
                      " ".join(r.stdout.split()))

    def test_nothing_is_held_while_the_public_repo_never_had_the_file(self):
        """A path the public repo has never had is not kept: a release
        brings its first copy, whatever it is (kit-v17: gate/gate.py
        lane_keeps), so nothing is refused, and the cut says the release
        brings it."""
        work = self.d / "public-work"
        self.git(self.d, "clone", "-q", str(self.public), str(work))
        self.git(work, "rm", "-q", "channels.json")
        self.git(work, "commit", "-q", "-m", "no channels.json yet")
        tree = self.git(work, "rev-parse", "HEAD^{tree}")
        fresh = self.git(work, "commit-tree", tree, "-m", "Release v0.1.0")
        self.git(work, "push", "-q", "--force", "origin", f"{fresh}:refs/heads/main")
        self.hand_edit("v0.1.5")
        self.assertTrue(self.kit_knows("origin/main"))
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("The public repo has no channels.json: v0.2.0's publish brings its own, the first: "
                      "stable v0.1.0, beta v0.1.5.", r.stdout)

    def test_the_live_checks_upgrade_from_stable_is_the_public_files(self):
        """The cut's live check upgrades from the release users on stable
        have, the public file's, not this checkout's main's (the review of
        2026-12-09)."""
        self.prepared()
        self.ci()
        self.land_promote("v0.1.5", "v0.1.5", "Promote v0.1.5 to stable and beta")
        self.env["LIVE_STUB_LOG"] = str(self.d / "live")
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        args = (self.d / "live.args").read_text().split("\n")
        self.assertEqual(args[args.index("--stable-from") + 1], "v0.1.0")

    def test_stable_said_unread_when_the_public_main_cannot_be_read(self):
        """The cut's last line said "stable stays unset" when the public
        main could not be read after the push; it says so (the review of
        2026-12-09)."""
        self.prepared()
        self.ci()
        hook = self.dev / ".git" / "hooks" / "pre-push"
        hook.write_text("#!/usr/bin/env bash\n"
                        'lines="$(cat)"\n'
                        'case "$lines" in *refs/tags/v0.2.0*) ;; *) exit 0 ;; esac\n'
                        'git remote set-url public /nonexistent/public.git\n')
        hook.chmod(0o755)
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stable stays (the public repo's main could not be read) when v0.2.0 publishes;", r.stdout)
        self.assertNotIn("stays unset", r.stdout)

    def test_a_heading_written_by_hand_takes_the_unreleased_notes(self):
        """A '## v0.2.0 (date)' heading already there when the version is
        prepared: the notes under '## Unreleased' are folded into it (the
        fold a second prepare made while TJ-5666's guard stood)."""
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(cl.replace(
            "## v0.1.0 (", "## v0.2.0 (2026-02-01)\n\n- Written by hand.\n\n## v0.1.0 (", 1))
        self.git(self.dev, "commit", "-q", "-am", "a heading by hand")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the notes under '## Unreleased' are folded into '## v0.2.0', which was there "
                      "already", r.stdout)
        cl = self.git(self.dev, "show", "origin/main:CHANGELOG.md")
        self.assertTrue(cl.startswith("# Changelog\n\n## Unreleased\n\n## v0.2.0 (2026-02-01)"), cl)
        self.assertLess(cl.index("## v0.2.0 ("), cl.index("- **Faster runs**"))
        self.assertLess(cl.index("- **Faster runs**"), cl.index("## v0.1.0 ("))
        self.assertEqual(cl.count("- Written by hand."), 1)

    def test_a_cancel_takes_the_tag_back_and_gives_its_notes_to_the_next_version(self):
        """P2-1 of the second review: --cancel deletes the tag (the publisher
        drops a release whose tag is gone, for good) and records the cancel,
        so release.sh refuses the version from then on and names the next,
        to which its notes, Fixed-in lines and upgrade notes go back."""
        (self.dev / "docs" / "upgrading.md").write_text(
            "# Upgrading\n\n### Unreleased\n\n- a note\n")
        (self.dev / "docs" / "troubleshooting.md").write_text(
            "# Troubleshooting\n\n### a fix\n- **Fixed in:** unreleased\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "notes")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.origin_tags())
        # The pre-push hook installed: it lets --cancel's own delete through
        # (and no delete by hand).
        self.git(self.dev, "config", "core.hooksPath", str(self.dev / "scripts" / "hooks"))
        r = subprocess.run(["git", "push", "-q", "origin", ":refs/tags/v0.2.0"], cwd=self.dev,
                           capture_output=True, text=True, env=self.env)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("cancel a release with scripts/release.sh v0.2.0 --cancel", r.stderr)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓ deleted the tag v0.2.0 from origin", r.stdout)
        self.assertIn("✓ v0.2.0 is cancelled: its tag is gone and CHANGELOG.md on main says so; "
                      "what it held is under '## Unreleased' again. The next release is v0.2.1: "
                      "scripts/release.sh v0.2.1 --prepare.", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.git(self.dev, "fetch", "-q", "origin")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", "origin/main"),
                         "Cancel v0.2.0: never published; what it held goes to the next release")
        cl = self.git(self.dev, "show", "origin/main:CHANGELOG.md")
        self.assertTrue(cl.startswith("# Changelog\n\n## Unreleased\n\n- **Faster runs**"), cl)
        self.assertIn("\n## v0.2.0 (cancelled)\n\nNot released: what it held is in the next "
                      "release.\n\n## v0.1.0 (2026-01-01)", cl)
        self.assertEqual(self.git(self.dev, "show", "origin/main:docs/upgrading.md"),
                         "# Upgrading\n\n### Unreleased\n\n- a note")
        self.assertIn("- **Fixed in:** unreleased",
                      self.git(self.dev, "show", "origin/main:docs/troubleshooting.md"))
        self.assertIn('version = "0.1.0"', self.origin_version())
        self.assertIn('"taxjson>=0.1.0"', self.git(
            self.dev, "show", "origin/main:packages/taxjson-fetch/pyproject.toml"))
        for args in (("v0.2.0", "--prepare"), ("v0.2.0",)):
            with self.subTest(args=args):
                r = self.release(*args)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("v0.2.0 was cancelled (CHANGELOG.md: '## v0.2.0 (cancelled)'): the "
                              "publisher never publishes a cancelled version, even tagged again — "
                              "release the next one: scripts/release.sh v0.2.1 --prepare", r.stdout)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled already", r.stdout)
        r = self.release("v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cl = self.git(self.dev, "show", "origin/main:CHANGELOG.md")
        # (a fresh "## Unreleased", then the old file from its line 2, a blank)
        self.assertRegex(cl, r"^# Changelog\n\n## Unreleased\n\n\n## v0\.2\.1 \(\d{4}-\d\d-\d\d\)\n\n"
                             r"- \*\*Faster runs\*\*")
        self.assertIn("### v0.2.1", self.git(self.dev, "show", "origin/main:docs/upgrading.md"))
        self.assertIn("- **Fixed in:** `v0.2.1`",
                      self.git(self.dev, "show", "origin/main:docs/troubleshooting.md"))

    def two_waiting(self):
        """v0.2.0 and v0.2.1 both cut, neither published (v0.2.1 prepared on
        top of later work)."""
        self.prepared()
        self.ci()
        self.assertEqual(self.release("v0.2.0").returncode, 0)
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(
            cl.replace("## Unreleased\n", "## Unreleased\n\n### Changed\n\n- Later work.\n", 1))
        self.git(self.dev, "commit", "-q", "-am", "later work")
        self.git(self.dev, "push", "-q", "origin", "main")
        for args in (("v0.2.1", "--prepare"), ("v0.2.1",)):
            r = self.release(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def tags_on_origin(self):
        return sorted(line.split("refs/tags/")[1] for line in self.git(
            self.dev, "ls-remote", "--tags", "origin").splitlines() if "^{}" not in line)

    def test_two_waiting_releases_are_cancelled_the_newest_first(self):
        """Round 3 of the review: the older one first was refused only after
        its tag was gone, and again on every run, main never marked. Now it
        is refused before anything changes, naming the one to cancel first;
        the newest first, then the older, both go."""
        self.two_waiting()
        head = self.git(self.dev, "rev-parse", "origin/main")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("v0.2.1 is prepared above v0.2.0 ('## v0.2.1 (…)' is the first section under "
                      "'## Unreleased'): cancel it first — scripts/release.sh v0.2.1 --cancel — then "
                      "v0.2.0. Nothing changed: the tag of v0.2.0 is still on origin.", r.stdout)
        self.assertEqual(self.tags_on_origin(), ["v0.1.0", "v0.2.0", "v0.2.1"])
        self.git(self.dev, "fetch", "-q", "origin")
        self.assertEqual(self.git(self.dev, "rev-parse", "origin/main"), head)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        for tag in ("v0.2.1", "v0.2.0"):
            r = self.release(tag, "--cancel")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("The next release is v0.2.2: scripts/release.sh v0.2.2 --prepare.", r.stdout)
        self.assertEqual(self.tags_on_origin(), ["v0.1.0"])
        self.git(self.dev, "fetch", "-q", "origin")
        cl = self.git(self.dev, "show", "origin/main:CHANGELOG.md")
        self.assertRegex(cl, r"^# Changelog\n\n## Unreleased\n\n- \*\*Faster runs\*\*[^\n]*\n- Fix a typo\.\n\n"
                             r"### Changed\n\n- Later work\.\n\n## v0\.2\.1 \(cancelled\)\n\n[^\n]+\n\n"
                             r"## v0\.2\.0 \(cancelled\)\n\n[^\n]+\n\n## v0\.1\.0 \(2026-01-01\)")
        # (the version lines go back to v0.1.0's: the cancel of v0.2.1 is no version commit of v0.2.0)
        self.assertIn('version = "0.1.0"', self.origin_version())
        self.assertIn('"taxjson>=0.1.0"', self.git(
            self.dev, "show", "origin/main:packages/taxjson-fetch/pyproject.toml"))
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled already", r.stdout)

    CANCEL = "Cancel v0.2.0: never published; what it held goes to the next release"
    # Where release.sh keeps this clone's copy of the tag until the cancel is done.
    COPY = "refs/taxjson/cancelled/v0.2.0"
    # scripts/land.sh stand-ins: a landing that fails, one still waiting on its pull request.
    LAND_FAILS = "#!/usr/bin/env bash\necho '(stand-in land.sh) a check failed'\nexit 1\n"
    LAND_WAITS = "#!/usr/bin/env bash\necho '(stand-in land.sh) the pull request still waits on its checks'\nexit 3\n"

    def cut(self):
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.git(self.dev, "rev-parse", "v0.2.0")

    def land_as(self, text):
        """scripts/land.sh replaced by `text` (None: put back), a change git
        does not see (the cancel refuses a tree that is not clean)."""
        land = self.dev / "scripts" / "land.sh"
        if text is None:
            land.write_text(self.__dict__.pop("_land"))
            self.git(self.dev, "update-index", "--no-assume-unchanged", "scripts/land.sh")
            return
        self._land = land.read_text()
        self.git(self.dev, "update-index", "--assume-unchanged", "scripts/land.sh")
        land.write_text(text)

    def origin_main(self):
        self.git(self.dev, "fetch", "-q", "origin")
        return self.git(self.dev, "rev-parse", "origin/main")

    def said(self, r):
        return " ".join((r.stdout + r.stderr).split())

    def racing_publish(self, ref):
        """v0.2.0 cut, and origin publishing it, as a publisher run reaching
        it would, when `ref` is pushed there."""
        self.cut()
        hook = self.origin / "hooks" / "post-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        f"  [ \"$ref\" = {ref} ] || continue\n"
                        f"  git push -q \"{self.public}\" \"$(git rev-parse -q --verify refs/tags/v0.2.0 || echo $old):refs/tags/v0.2.0\"\n"
                        "done\n")
        hook.chmod(0o755)

    def assertLostAndSaid(self, r, back, head):
        """The cancel stopped, the release out: its tag on origin (`back`:
        what the message says of it), nothing landed, and the reset that
        takes back the record, made here, named."""
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        rec = self.git(self.dev, "rev-parse", "--short", "HEAD")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s"), self.CANCEL)
        self.assertIn("✗ v0.2.0 was published while it was being cancelled: a publisher run reached it "
                      f"first, and the public repo has it now. {back}. The release is out; the record "
                      "of its cancel is on local main, not landed, and is wrong now: take it back with "
                      f"git reset --keep {rec}~1 (it drops that commit and any on top of it). Then release "
                      "the next version (scripts/release.sh v0.2.1 --prepare), and roll a channel back "
                      "with scripts/promote.sh.", self.said(r))
        self.assertTrue(self.origin_tags())
        self.assertEqual(self.origin_main(), head, "nothing landed")
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")

    def test_a_publish_that_races_the_delete_stops_the_cancel(self):
        """The publisher can publish the release between the cancel's last
        look at the public repo and the tag's delete: read again after the
        delete, the tag is put back on origin and the cancel stops before
        its record lands, naming the reset that takes the record back."""
        self.racing_publish("refs/tags/v0.2.0")
        head = self.origin_main()
        r = self.release("v0.2.0", "--cancel")
        self.assertIn("✓ deleted the tag v0.2.0 from origin", r.stdout)
        self.assertLostAndSaid(r, "Its tag is back on origin", head)

    def test_a_publish_during_the_checks_stops_the_cancel_before_the_delete(self):
        """Backlog TJ-5830, the window the order leaves: the tag is on origin
        while the checks run here (minutes), and a publisher run can publish
        the release then. The public repo is read again before the delete:
        the tag is never deleted, nothing lands."""
        self.cut()
        self.env["CI_STUB_THEN"] = f'git push -q "{self.public}" refs/tags/v0.2.0'
        head = self.origin_main()
        r = self.release("v0.2.0", "--cancel")
        self.assertNotIn("deleted the tag", r.stdout)
        self.assertLostAndSaid(r, "Its tag is still on origin", head)

    def test_a_publish_the_cancel_could_not_see_is_said_by_the_next_run(self):
        """A publish that raced the delete, and the public repo unreadable
        right after it: the first run stops ("could not be read again"), the
        tag deleted, the record here. Run again once the repo can be read,
        the cancel finds the release published and its record made: it puts
        the tag back from this clone's and names the reset."""
        self.cut()
        hidden = self.d / "public.hidden"
        hook = self.origin / "hooks" / "post-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  [ \"$ref\" = refs/tags/v0.2.0 ] || continue\n"
                        f"  git push -q \"{self.public}\" \"$old:refs/tags/v0.2.0\"\n"
                        f"  mv \"{self.public}\" \"{hidden}\"\n"
                        "done\n")
        hook.chmod(0o755)
        head = self.origin_main()
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ the public repo could not be read again after the delete: run "
                      "scripts/release.sh v0.2.0 --cancel again once it can be", self.said(r))
        self.assertFalse(self.origin_tags())
        hook.unlink()
        os.rename(hidden, self.public)
        r = self.release("v0.2.0", "--cancel")
        self.assertLostAndSaid(r, "Its tag is back on origin", head)

    def test_a_publish_during_the_landing_puts_the_tag_back_and_names_the_revert(self):
        """A publisher run already in flight at the delete (it had taken the
        tag) publishes the release while the record lands. The public repo is
        read once more after the landing: the tag goes back on origin from
        this clone's copy, kept until then, and the revert of the landed
        record is named."""
        obj = self.cut()
        hook = self.origin / "hooks" / "post-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  [ \"$ref\" = refs/heads/main ] || continue\n"
                        f"  git push -q \"{self.public}\" {obj}:refs/tags/v0.2.0\n"
                        "done\n")
        hook.chmod(0o755)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✓ landed 1 commit(s) on main", r.stdout)
        rec = self.git(self.dev, "rev-parse", "--short", "origin/main")
        self.assertIn("✗ v0.2.0 was published while it was being cancelled: a publisher run reached it "
                      "first, and the public repo has it now. Its tag is back on origin. The release is "
                      "out; the record of its cancel has landed on main and is wrong now: take it back "
                      f"with git revert --no-edit {rec}, then scripts/land.sh.", self.said(r))
        self.assertTrue(self.origin_tags())
        self.assertEqual(self.git(self.dev, "rev-parse", "refs/tags/v0.2.0"), obj)
        hook.unlink()
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"Its tag is still on origin. The release is out; the record of its cancel has "
                      f"landed on main and is wrong now: take it back with git revert --no-edit {rec}",
                      self.said(r))

    def test_a_publish_after_a_landing_that_failed_puts_the_tag_back(self):
        """The record did not land (the tag gone, this clone's copy kept),
        and a publisher run that had taken the tag published it: run again,
        the cancel puts the tag back from that copy and names the reset."""
        obj = self.cut()
        head = self.origin_main()
        self.land_as(self.LAND_FAILS)
        self.assertEqual(self.release("v0.2.0", "--cancel").returncode, 1)
        self.land_as(None)
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "", "no tag here either")
        self.assertEqual(self.git(self.dev, "rev-parse", self.COPY), obj, "the copy is kept aside")
        self.git(self.dev, "push", "-q", str(self.public), f"{obj}:refs/tags/v0.2.0")
        r = self.release("v0.2.0", "--cancel")
        self.assertLostAndSaid(r, "Its tag is back on origin", head)

    def test_a_read_that_failed_after_the_delete_is_finished_by_the_next_run(self):
        """The public repo unreadable right after the delete (nothing
        published): the first run stops, this clone's copy of the tag kept.
        The next run lands the record, reads the public repo once more and
        drops the copy: the cancel is done in two runs."""
        self.cut()
        hidden = self.d / "public.hidden"
        hook = self.origin / "hooks" / "post-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  [ \"$ref\" = refs/tags/v0.2.0 ] || continue\n"
                        f"  mv \"{self.public}\" \"{hidden}\"\n"
                        "done\n")
        hook.chmod(0o755)
        self.assertEqual(self.release("v0.2.0", "--cancel").returncode, 1)
        hook.unlink()
        os.rename(hidden, self.public)
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.assertTrue(self.git(self.dev, "for-each-ref", self.COPY), "the copy kept aside")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓ v0.2.0 is cancelled", r.stdout)
        self.assertEqual(self.git(self.dev, "for-each-ref", self.COPY), "", "the copy goes")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", "origin/main"), self.CANCEL)
        r = self.release("v0.2.0", "--cancel")
        self.assertIn("v0.2.0 is cancelled already", r.stdout)

    def test_the_cancel_runs_the_hook_and_reads_the_public_remote_only(self):
        self.cut()
        # the pre-push hook is run, though not installed: one that refuses
        # the delete stops the cancel before its record is made
        hook = self.dev / "scripts" / "hooks" / "pre-push"
        saved = hook.read_text()
        hook.write_text('in="$(cat)"\ncase "$in" in "(delete) "*) echo "stub hook: no" >&2; exit 1 ;; esac\n')
        self.git(self.dev, "commit", "-q", "-am", "a hook that refuses a delete")
        self.git(self.dev, "push", "-q", "origin", "main")
        head = self.git(self.dev, "rev-parse", "HEAD")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("the pre-push hook refuses the delete of the tag v0.2.0 (above) — nothing "
                      "changed, the tag is still on origin.", self.said(r))
        self.assertIn("stub hook: no", r.stdout + r.stderr)
        self.assertTrue(self.origin_tags(), "the tag stays")
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"), head, "no record made")
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        hook.write_text(saved)
        self.git(self.dev, "commit", "-q", "-am", "the hook back")
        self.git(self.dev, "push", "-q", "origin", "main")
        # published on the public repo: no setting points the check elsewhere
        self.git(self.dev, "push", "-q", str(self.public), "v0.2.0")
        empty = self.d / "empty.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(empty))
        self.git(self.dev, "remote", "add", "mirror", str(empty))
        self.env["TAXJSON_PUBLIC_REMOTE"] = "mirror"
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is published: a published release is never cancelled", r.stdout)
        del self.env["TAXJSON_PUBLIC_REMOTE"]
        # a `public` that lists no release tag tells no published release apart
        self.git(self.dev, "remote", "set-url", "public", str(empty))
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("the remote 'public' cannot be read, or lists no release tag", r.stdout)
        self.assertTrue(self.origin_tags(), "the tag stays")

    def test_a_cancel_is_checked_here_then_untagged_then_landed(self):
        """Backlog TJ-5830, the owner's order ("check locally, untag, land"):
        the cancel deleted the tag first and landed its record after, and with
        lines naming a `--json` under "## Unreleased" the record failed the
        suite's JSON contract check in its own pull request ("## vX.Y.Z
        (cancelled)" read as the newest release), the tag gone already. Now
        the record is checked here first by what reads its lines (scripts/ci.sh
        --release-edits), the tag still on origin; then the tag goes, at once;
        then the record lands."""
        self.commit_changelog("### Changed\n\n- `tjs sum --json` drops `x`.\n"
                              "- `tjs carryover --json` adds `y` (schema_version stays).\n")
        self.cut()
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(
            cl.replace("## Unreleased\n", "## Unreleased\n\n### Fixed\n\n- `tjs gains --json` fixed.\n", 1))
        self.git(self.dev, "commit", "-q", "-am", "later work")
        self.git(self.dev, "push", "-q", "origin", "main")
        log = self.d / "ci.log"
        self.env["CI_STUB_LOG"] = str(log)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(log.read_text().splitlines(), ["--release-edits"])
        # What the checks ran on: the record, not landed, the tag still on origin.
        head, main = (self.d / "ci.log.heads").read_text().split()
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", head), self.CANCEL)
        self.assertNotEqual(head, main)
        self.assertIn("refs/tags/v0.2.0", (self.d / "ci.log.origin").read_text())
        # Every `--json` line back under "## Unreleased", above "## v0.2.0
        # (cancelled)", which the suite's readers take for no release.
        seen = (self.d / "ci.log.changelog").read_text()
        for line in ("`tjs sum --json`", "`tjs carryover --json`", "`tjs gains --json`"):
            self.assertLess(seen.index(line), seen.index("\n## v0.2.0 (cancelled)\n"), line)
        self.assertEqual(releases(seen), ["v0.1.0"])
        self.assertEqual(RELEASE.search(seen).group(1), "v0.1.0")
        # Then the tag went, then the record landed.
        out = r.stdout
        self.assertLess(out.index("== the cancel's checks"), out.index("✓ deleted the tag v0.2.0 from origin"))
        self.assertLess(out.index("✓ deleted the tag"), out.index("✓ landed 1 commit(s) on main"))
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.origin_main(), head)
        self.assertEqual(self.git(self.dev, "show", "origin/main:CHANGELOG.md"), seen.strip())

    def test_a_cancel_whose_checks_fail_keeps_its_tag(self):
        """Backlog TJ-5830: a record the checks refuse deletes nothing and
        lands nothing; a fix on top of it, then --cancel again: checked,
        untagged, then both landed."""
        self.cut()
        head = self.origin_main()
        self.env["CI_STUB_FAIL"] = "--release-edits"
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ the cancel's checks FAILED (above) — the tag v0.2.0 is still on origin, so "
                      "v0.2.0 still publishes after the publisher's wait unless the cancel goes through, "
                      "and nothing landed. Its record is on local main: fix what failed in a commit on "
                      "top, then scripts/release.sh v0.2.0 --cancel again (it checks, deletes the tag, "
                      "then lands the record); or take it back: git reset --keep HEAD~1.", self.said(r))
        self.assertNotIn("deleted the tag", r.stdout)
        self.assertTrue(self.origin_tags())
        self.assertEqual(self.origin_main(), head)
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s"), self.CANCEL)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        (self.dev / "fix.txt").write_text("a made-up fix\n")
        self.git(self.dev, "add", "fix.txt")
        self.git(self.dev, "commit", "-q", "-m", "a fix for the check")
        del self.env["CI_STUB_FAIL"]
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLess(r.stdout.index("✓ deleted the tag v0.2.0 from origin"),
                        r.stdout.index("✓ landed 2 commit(s) on main"))
        self.assertFalse(self.origin_tags())
        self.origin_main()
        self.assertEqual(self.git(self.dev, "log", "-2", "--format=%s", "origin/main").split("\n"),
                         ["a fix for the check", self.CANCEL])

    def test_a_delete_refused_keeps_the_record_here_and_a_rerun_finishes(self):
        """Backlog TJ-5830: a delete refused after the checks leaves the
        record on local main and the tag on origin, nothing landed; the line
        the message names finishes the cancel."""
        self.cut()
        head = self.origin_main()
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  [ \"$new\" != 0000000000000000000000000000000000000000 ] "
                        "|| { echo 'made up: no delete today' >&2; exit 1; }\ndone\n")
        hook.chmod(0o755)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ the delete of the tag v0.2.0 on origin was refused (above). Nothing landed: the "
                      "record is on local main and the tag v0.2.0 still on origin, so v0.2.0 still "
                      "publishes after the publisher's wait. Once what refused it is fixed, run "
                      "scripts/release.sh v0.2.0 --cancel again (it checks, deletes the tag, then lands "
                      "the record).", self.said(r))
        self.assertTrue(self.origin_tags())
        self.assertEqual(self.origin_main(), head)
        hook.unlink()
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLess(r.stdout.index("✓ deleted the tag v0.2.0"), r.stdout.index("✓ landed 1 commit(s)"))
        self.assertIn("✓ v0.2.0 is cancelled", r.stdout)
        self.assertFalse(self.origin_tags())

    def test_a_landed_record_with_the_tag_still_on_origin_only_untags(self):
        """The record on origin/main and the tag still on origin (a delete
        refused once the record had landed): --cancel again deletes the tag
        and nothing else, whatever local main holds besides (other work not
        landed, a check that would fail): no check runs, nothing lands."""
        self.cut()
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        "  [ \"$new\" != 0000000000000000000000000000000000000000 ] "
                        "|| { echo 'made up: no delete today' >&2; exit 1; }\ndone\n")
        hook.chmod(0o755)
        self.assertEqual(self.release("v0.2.0", "--cancel").returncode, 1)
        self.git(self.dev, "push", "-q", "origin", "main")          # the record landed by hand
        hook.unlink()
        (self.dev / "other.txt").write_text("other work, not landed\n")
        self.git(self.dev, "add", "other.txt")
        self.git(self.dev, "commit", "-q", "-m", "other work")
        self.env["CI_STUB_FAIL"] = "--release-edits"
        self.env["CI_STUB_LOG"] = str(self.d / "ci.log")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓ v0.2.0 is cancelled: CHANGELOG.md on main says so and its tag is gone.", r.stdout)
        self.assertFalse(self.origin_tags())
        self.assertFalse((self.d / "ci.log").exists(), "no check ran")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", "origin/main"), self.CANCEL)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled already (CHANGELOG.md on main says so, and origin has no tag "
                      "v0.2.0).", r.stdout)

    def test_a_record_that_does_not_land_after_the_untag(self):
        """The tag is gone (the publisher drops the version for good) and
        the record's landing fails: it stays on local main, the message says
        so, and --cancel again lands it, with no check and no delete left."""
        self.cut()
        head = self.origin_main()
        self.land_as(self.LAND_FAILS)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ the record of the cancel of v0.2.0 did NOT land (above): the tag v0.2.0 is gone "
                      "from origin, so the publisher drops v0.2.0 for good, but CHANGELOG.md on main does "
                      "not say so yet. The record is on local main: fix what failed in a commit on top (a "
                      "flaky check: as it is), then scripts/release.sh v0.2.0 --cancel again (it lands "
                      "the record).", self.said(r))
        self.assertFalse(self.origin_tags())
        self.assertEqual(self.origin_main(), head)
        self.land_as(None)
        self.env["CI_STUB_LOG"] = str(self.d / "ci.log")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("✓ landed 1 commit(s) on main", r.stdout)
        self.assertNotIn("deleted the tag", r.stdout)
        self.assertFalse((self.d / "ci.log").exists(), "no check ran")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", "origin/main"), self.CANCEL)

    def test_a_record_whose_pull_request_waits_is_done_once_it_merges(self):
        self.cut()
        self.land_as(self.LAND_WAITS)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("✗ the record of the cancel of v0.2.0 waits on its pull request (above): the tag "
                      "v0.2.0 is gone from origin, so the publisher drops v0.2.0 for good, but "
                      "CHANGELOG.md on main does not say so yet. Once the pull request has merged: git "
                      "pull --rebase, then scripts/release.sh v0.2.0 --cancel again (it says it is done).",
                      self.said(r))
        self.land_as(None)
        self.git(self.dev, "push", "-q", "origin", "main")          # the pull request merged
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled already", r.stdout)

    def test_a_first_cancel_lands_its_record_alone(self):
        """Backlog TJ-5830: a cancel lands its record and nothing else. With
        other work committed here and not landed, a first run refuses,
        naming it, before anything changes; and a record that is not the
        oldest commit not landed is refused too."""
        self.cut()
        head = self.origin_main()
        (self.dev / "other.txt").write_text("other work, not landed\n")
        self.git(self.dev, "add", "other.txt")
        self.git(self.dev, "commit", "-q", "-m", "other work")
        other = self.git(self.dev, "rev-parse", "--short", "HEAD")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("local main has 1 commit(s) that have not landed — nothing changed: a cancel lands "
                      "its record alone. Land them first (scripts/land.sh), or take them off main, then "
                      f"cancel: {other} other work", self.said(r))
        self.assertTrue(self.origin_tags())
        self.assertEqual(self.git(self.dev, "rev-parse", "--short", "HEAD"), other)
        self.assertNotIn("(cancelled)", (self.dev / "CHANGELOG.md").read_text())
        self.git(self.dev, "reset", "-q", "--hard", head)
        # A record made under another subject (by hand) is not the cancel's.
        self.env["CI_STUB_FAIL"] = "--release-edits"
        self.assertEqual(self.release("v0.2.0", "--cancel").returncode, 1)
        self.git(self.dev, "commit", "-q", "--amend", "-m", "Record the cancel of v0.2.0")
        del self.env["CI_STUB_FAIL"]
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("CHANGELOG.md here says v0.2.0 is cancelled, but the oldest commit local main has "
                      "that has not landed is not the record of the cancel", self.said(r))
        self.assertTrue(self.origin_tags())

    def test_a_first_prepare_whose_landing_failed_is_prepared_again(self):
        self.land_as(self.LAND_FAILS)
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.land_as(None)
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("have not landed", r.stdout)

    def test_a_second_prepare_over_commits_not_landed_is_refused(self):
        """Backlog TJ-5833: with the version commit landed and a commit on
        top not landed, a second prepare went on as a first one: it folded
        that commit's notes into v0.2.0's and gave its Fixed-in line the
        version, and committed "release v0.2.0" with no version change, so the
        cut still tagged the landed version commit, which holds none of it.
        It is refused, nothing changed; landed first, the commit is the next
        release's, and the cut tags the version commit."""
        vc = self.prepared()
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(
            cl.replace("## Unreleased\n", "## Unreleased\n\n- A later fix.\n", 1))
        (self.dev / "docs" / "troubleshooting.md").write_text(
            "# Troubleshooting\n\n### later\n- **Fixed in:** unreleased\n")
        self.git(self.dev, "commit", "-q", "-am", "a later fix")
        later = self.git(self.dev, "rev-parse", "HEAD")
        files = {f: (self.dev / f).read_text() for f in ("CHANGELOG.md", "docs/troubleshooting.md",
                                                         "pyproject.toml")}
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        self.assertIn(f"v0.2.0 is prepared: its version commit {vc[:9]} is on main, and local main has "
                      "1 commit(s) on top of origin/main that have not landed — nothing changed.", said)
        self.assertIn("Land them first (scripts/land.sh); their notes stay under '## Unreleased'.", said)
        self.assertEqual(self.git(self.dev, "rev-parse", "HEAD"), later)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        self.assertEqual({f: (self.dev / f).read_text() for f in files}, files)
        self.assertIn('version = "0.2.0"', self.origin_version())
        self.assertEqual(self.git(self.dev, "rev-parse", "origin/main"), vc)
        self.git(self.dev, "push", "-q", "origin", "main")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"== v0.2.0: the version commit is {vc[:9]} \"release v0.2.0\" — main has 1 later "
                      "commit(s); they are not in v0.2.0 ==", r.stdout)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)

    def test_a_published_release_is_never_cancelled(self):
        self.prepared()
        self.ci()
        self.assertEqual(self.release("v0.2.0").returncode, 0)
        self.git(self.dev, "push", "-q", str(self.public), "v0.2.0")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is published: a published release is never cancelled — release "
                      "the next version (scripts/release.sh v0.2.1 --prepare)", r.stdout)
        self.assertTrue(self.origin_tags(), "the tag stays")

    def test_a_promote_that_lands_during_the_live_check_is_said_not_refused(self):
        """A promote that lands while the cut waits (its live check here)
        holds nothing back: the tag is pushed, and the cut says main names
        another release than the public file, which the publish keeps. (The
        stand-in is in the version commit: the cut runs that commit's own
        check, backlog TJ-5880.)"""
        other = self.other_clone()
        self._stub("live_install_check.sh", "#!/usr/bin/env bash\n"
                   f'other="{other}"\n'
                   'git -C "$other" pull -q origin main\n'
                   "printf '{\\n  \"stable\": \"v0.1.5\",\\n  \"beta\": \"v0.1.5\"\\n}\\n' "
                   '> "$other/channels.json"\n'
                   'git -C "$other" commit -q -am "Promote v0.1.5 to stable and beta"\n'
                   'git -C "$other" push -q origin main\n'
                   "printf '\\nPASS: a stand-in that landed a promote meanwhile\\n'\n",
                   where=self.dev / "scripts")
        self.git(self.dev, "commit", "-q", "-am", "a live check that lands a promote meanwhile")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.origin_tags())
        self.assertIn("PASS: a stand-in that landed a promote meanwhile", r.stdout)
        self.assertIn(self.KEPT + "stable v0.1.0, beta v0.1.0.\n"
                      "  main's channels.json names v0.1.5 for stable, the public one v0.1.0: a "
                      "fast-lane tag moves it, not this release (scripts/promote.sh v0.1.5 makes one, "
                      "or says the one waiting).\n"
                      "  main's channels.json names v0.1.5 for beta, the public one v0.1.0: a fast-lane "
                      "tag moves it, not this release (scripts/promote.sh v0.1.5 beta makes one, or "
                      "says the one waiting).\n"
                      "stable stays v0.1.0 when v0.2.0 publishes;", r.stdout)

    def test_a_version_commit_at_mains_tip_says_the_public_file(self):
        self.prepared()
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(self.KEPT + "stable v0.1.0, beta v0.1.0.\nstable stays v0.1.0 when "
                      "v0.2.0 publishes;", r.stdout)
        self.assertNotIn("main's channels.json names", r.stdout)
        self.assertNotIn("WARNING", r.stdout)


class TestTheNoteMerges(unittest.TestCase):
    """scripts/release.sh's two awk programs, run as it runs them, under
    every awk this machine has (awk, and gawk, mawk, busybox when there):
    NOTES_AWK (CHANGELOG.md) and UPGRADING_AWK (docs/upgrading.md). A line
    in a fenced code block is no heading; "## vN (cancelled)" sections stand
    between "## Unreleased" and the version; every "### Unreleased" merges."""

    TEXT = (REPO / "scripts" / "release.sh").read_text(encoding="utf-8")

    def awk(self, name, text, tag, mode):
        prog = re.search(rf'^{name}="\$\(cat <<\'AWK\'\n(.*?)^AWK\n\)"$', self.TEXT, re.M | re.S).group(1)
        awks = [["awk"]] + [[a] for a in ("gawk", "mawk") if shutil.which(a)] \
            + ([["busybox", "awk"]] if shutil.which("busybox") else [])
        outs = set()
        for a in awks:
            r = subprocess.run(a + ["-v", f"tag={tag}", "-v", f"mode={mode}", prog],
                               input=text, capture_output=True, text=True, timeout=60)
            outs.add((r.returncode, r.stdout))
        self.assertEqual(len(outs), 1, f"the awks differ: {outs}")
        return outs.pop()

    def test_a_fence_holds_no_heading(self):
        cl = ("# Changelog\n\n## Unreleased\n\n### Added\n\n- u added\n\n"
              "```sh\n# a comment\n## not a heading\n### nor this\n```\n\n"
              "## v1.1.0 (2026-01-02)\n\n### Added\n\n- x added\n\n## v1.0.0 (2026-01-01)\n\n- old\n")
        rc, out = self.awk("NOTES_AWK", cl, "v1.1.0", "fold")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out, "# Changelog\n\n## Unreleased\n\n## v1.1.0 (2026-01-02)\n\n### Added\n\n"
                              "- x added\n- u added\n\n```sh\n# a comment\n## not a heading\n"
                              "### nor this\n```\n\n## v1.0.0 (2026-01-01)\n\n- old\n")
        up = ("# Upgrading\n\n### Unreleased\n\nlead\n\n~~~\n# a comment\n### no\n~~~\n\n"
              "#### a part\n\n- note\n\n### v1.1.0\n\nx\n\n### v1.0.0\n\n- old\n")
        rc, out = self.awk("UPGRADING_AWK", up, "v1.1.0", "fold")
        self.assertEqual(out, "# Upgrading\n\n### v1.1.0\n\nx\n\nlead\n\n~~~\n# a comment\n### no\n~~~\n\n"
                              "#### a part\n\n- note\n\n### v1.0.0\n\n- old\n")

    def test_cancelled_sections_stand_between(self):
        cl = ("# Changelog\n\n## Unreleased\n\n- u\n\n## v1.2.0 (cancelled)\n\nNot released.\n\n"
              "## v1.1.0 (2026-01-02)\n\n- x\n\n## v1.0.0 (2026-01-01)\n\n- old\n")
        rc, out = self.awk("NOTES_AWK", cl, "v1.1.0", "cancel")
        self.assertEqual(out, "# Changelog\n\n## Unreleased\n\n- x\n- u\n\n## v1.2.0 (cancelled)\n\n"
                              "Not released.\n\n## v1.1.0 (cancelled)\n\nNot released: what it held is "
                              "in the next release.\n\n## v1.0.0 (2026-01-01)\n\n- old\n")
        rc, _out = self.awk("NOTES_AWK", cl.replace("(cancelled)", "(2026-01-03)"), "v1.1.0", "cancel")
        self.assertEqual(rc, 3, "a release section between: refused")

    def test_every_unreleased_heading_merges(self):
        up = "# Upgrading\n\n### Unreleased\n\nu1\n\n### v1.1.0\n\nx\n\n### Unreleased\n\nu2\n"
        self.assertEqual(self.awk("UPGRADING_AWK", up, "v1.1.0", "fold")[1],
                         "# Upgrading\n\n### v1.1.0\n\nx\n\nu1\n\nu2\n")
        self.assertEqual(self.awk("UPGRADING_AWK", up, "v1.1.0", "cancel")[1],
                         "# Upgrading\n\n### Unreleased\n\nx\n\nu1\n\nu2\n")


class TestACancelledTagIsNoRelease(_ReleaseRepo):
    """While a cancel is not done (its record's landing waited on its pull
    request, which merged, and the owner went on), this clone keeps its copy
    of the tag aside (refs/taxjson/cancelled/vX.Y.Z), not under refs/tags/:
    the next --prepare's last release (`git describe --tags`), a tag listing
    and the cut's bare clone never read the cancelled version as a release.
    v0.2.0's cycle added a layout feature naming 0.2.0: once v0.2.0 is
    cancelled, the prepare of v0.2.1 refuses it, since the last release is
    v0.1.0."""

    BASE = 'FEATURES = (\n    Feature("base_layout", "0.1.0", "there since v0.1.0"),\n)\n'
    LAND_WAITS = "#!/usr/bin/env bash\necho '(stand-in land.sh) the pull request still waits on its checks'\nexit 3\n"

    def write_changelog(self, unreleased):
        # (v0.1.0's own tree holds requires.py, as every real release does)
        lib = self.dev / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True, exist_ok=True)
        if not (lib / "requires.py").exists():
            (lib / "requires.py").write_text(self.BASE)
        super().write_changelog(unreleased)

    def test_the_next_prepare_reads_the_release_before_the_cancelled_one(self):
        lib = self.dev / "src" / "taxjson" / "lib"
        new = self.BASE.replace(
            "),\n)", "),\n    Feature(\"made_up_layout\", \"0.2.0\", \"a layout feature new in v0.2.0\"),\n)", 1)
        self.assertNotEqual(new, self.BASE)
        (lib / "requires.py").write_text(new)
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "a layout feature new in v0.2.0")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        self.ci()
        self.assertEqual(self.release("v0.2.0").returncode, 0)
        obj = self.git(self.dev, "rev-parse", "v0.2.0")
        land = self.dev / "scripts" / "land.sh"
        real = land.read_text()
        self.git(self.dev, "update-index", "--assume-unchanged", "scripts/land.sh")
        land.write_text(self.LAND_WAITS)
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("waits on its pull request", r.stdout)
        land.write_text(real)
        self.git(self.dev, "update-index", "--no-assume-unchanged", "scripts/land.sh")
        self.git(self.dev, "push", "-q", "origin", "main")          # the pull request merged
        # The copy is aside, where nothing reads it as a release.
        self.assertEqual(self.git(self.dev, "rev-parse", "refs/taxjson/cancelled/v0.2.0"), obj)
        self.assertEqual(self.git(self.dev, "tag", "-l", "v0.2.0"), "")
        self.assertEqual(self.git(self.dev, "describe", "--tags", "--abbrev=0"), "v0.1.0")
        bare = self.d / "bare.git"
        self.git(self.d, "clone", "-q", "--bare", str(self.dev), str(bare))
        self.assertEqual(self.git(bare, "for-each-ref", "--format=%(refname)", "refs/tags", "refs/taxjson"),
                         "refs/tags/v0.1.0")
        # The next version's prepare, the cancel not run again.
        r = self.release("v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("src/taxjson/lib/requires.py FEATURES new since v0.1.0: made_up_layout (0.2.0) — this "
                      "release, 0.2.1, is the first that reads a feature new since the last one", r.stdout)
        # The cancel run again says it is done, and the copy goes.
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled already", r.stdout)
        self.assertEqual(self.git(self.dev, "for-each-ref", "refs/taxjson"), "")

    # Backlog TJ-5865: another clone, which fetched the tag before the cancel,
    # keeps it under refs/tags/ (a fetch removes no tag). Its prepare and its
    # cut delete it first, and say so.
    MOVED = ("aside, to refs/taxjson/cancelled/v0.2.0: CHANGELOG.md records v0.2.0 as cancelled and "
             "neither origin nor the public repo has its tag (this clone fetched it before the cancel).")

    def assertMovedAside(self, clone, r, obj):
        """The tag is under refs/taxjson/cancelled/, never deleted, and said
        with its object id (the review of 2026-12-09)."""
        self.assertIn(f"Moved the local tag v0.2.0 ({obj}) " + self.MOVED, r.stdout)
        self.assertEqual(self.git(clone, "tag", "-l", "v0.2.0"), "")
        self.assertEqual(self.git(clone, "rev-parse", "refs/taxjson/cancelled/v0.2.0"), obj)

    def clone_with_the_tag(self):
        """Another clone of origin, made while v0.2.0's tag is there, with
        the public remote."""
        other = self.d / "other"
        self.git(self.d, "clone", "-q", str(self.origin), str(other))
        public_remote(self.git, other, self.public)
        self.assertEqual(self.git(other, "tag", "-l", "v0.2.0"), "v0.2.0")
        return other

    def release_in(self, clone, *args):
        return subprocess.run(["bash", str(clone / "scripts" / "release.sh"), *args], cwd=self.d,
                              capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL)

    def cut_then_cancel(self):
        """v0.2.0 cut, another clone made then, v0.2.0 cancelled here; the
        other clone pulled since: (the other clone)."""
        self.prepared()
        self.ci()
        self.assertEqual(self.release("v0.2.0").returncode, 0)
        other = self.clone_with_the_tag()
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.git(other, "pull", "-q", "origin", "main")
        self.assertEqual(self.git(other, "tag", "-l", "v0.2.0"), "v0.2.0", "a fetch removes no tag")
        self.assertEqual(self.git(other, "describe", "--tags", "--abbrev=0"), "v0.2.0")
        return other

    def test_another_clones_prepare_drops_the_cancelled_tag_it_fetched(self):
        lib = self.dev / "src" / "taxjson" / "lib"
        (lib / "requires.py").write_text(self.BASE.replace(
            "),\n)", "),\n    Feature(\"made_up_layout\", \"0.2.0\", \"a layout feature new in v0.2.0\"),\n)", 1))
        self.git(self.dev, "commit", "-q", "-am", "a layout feature new in v0.2.0")
        self.git(self.dev, "push", "-q", "origin", "main")
        other = self.cut_then_cancel()
        obj = self.git(other, "rev-parse", "refs/tags/v0.2.0")
        r = self.release_in(other, "v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertMovedAside(other, r, obj)
        # Its last release is v0.1.0 then: the feature naming 0.2.0 is refused.
        self.assertIn("src/taxjson/lib/requires.py FEATURES new since v0.1.0: made_up_layout (0.2.0)", r.stdout)
        self.assertEqual(self.git(other, "describe", "--tags", "--abbrev=0"), "v0.1.0")

    def test_another_clones_cut_drops_the_cancelled_tag_it_fetched(self):
        other = self.cut_then_cancel()
        r = self.release("v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.git(other, "pull", "-q", "origin", "main")
        self.ci()
        log = self.d / "live"
        self.env["LIVE_STUB_LOG"] = str(log)
        obj = self.git(other, "rev-parse", "refs/tags/v0.2.0")
        r = self.release_in(other, "v0.2.1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertMovedAside(other, r, obj)
        # The live check's bare clone: no cancelled version to upgrade from.
        tags = (self.d / "live.tags").read_text().split("\n")
        self.assertEqual(sorted(line.split()[0] for line in tags if line), ["v0.1.0", "v0.2.1"])

    def test_a_release_that_published_after_all_keeps_its_tag(self):
        """The review of 2026-12-09: a publisher run in flight at the
        cancel's delete published v0.2.0 after all (the public repo has its
        tag; origin has none, origin/main the record). Another clone's
        prepare read only origin and deleted its tag of a published release;
        now it reads the public repo first, refuses, keeps the tag and names
        the revert and the --cancel that puts the tag back."""
        other = self.cut_then_cancel()
        self.git(other, "push", "-q", str(self.public), "v0.2.0")    # the run in flight
        obj = self.git(other, "rev-parse", "refs/tags/v0.2.0")
        head = self.git(other, "rev-parse", "HEAD")
        r = self.release_in(other, "v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        said = " ".join(r.stdout.split())
        record = self.git(self.dev, "log", "-1", "--format=%h", "--grep=^Cancel v0.2.0: ", "origin/main")
        self.assertIn(f"v0.2.0 is recorded as cancelled (CHANGELOG.md: '## v0.2.0 (cancelled)'), but the "
                      f"public repo has its tag: it published after all (a publisher run in flight at the "
                      f"cancel's delete) — nothing changed, and the local tag v0.2.0 ({obj}) is kept.", said)
        self.assertIn(f"git revert {record} on main", said)
        self.assertIn("scripts/release.sh v0.2.0 --cancel finds the publish", said)
        self.assertEqual(self.git(other, "rev-parse", "refs/tags/v0.2.0"), obj)
        self.assertEqual(self.git(other, "for-each-ref", "refs/taxjson"), "")
        self.assertEqual(self.git(other, "rev-parse", "HEAD"), head)

    def test_a_cancel_not_done_on_origin_refuses_the_other_clones_prepare(self):
        # The record landed, the tag still on origin (the delete refused):
        # the cancel is not done, and nothing is deleted or changed.
        self.prepared()
        self.ci()
        self.assertEqual(self.release("v0.2.0").returncode, 0)
        other = self.clone_with_the_tag()
        cl = (other / "CHANGELOG.md").read_text()
        self.assertIn("\n## v0.2.0 (", cl)
        (other / "CHANGELOG.md").write_text(cl.replace(
            "\n## v0.2.0 (", "\n## v0.2.0 (cancelled)\n\nNot released.\n\n## v0.2.0 (", 1))
        self.git(other, "commit", "-q", "-am", "a made-up cancel record, the tag still on origin")
        head = self.git(other, "rev-parse", "HEAD")
        r = self.release_in(other, "v0.2.1", "--prepare")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("v0.2.0 is cancelled (CHANGELOG.md: '## v0.2.0 (cancelled)'), but origin still has "
                      "its tag: the cancel is not done — finish it first (scripts/release.sh v0.2.0 "
                      "--cancel)", r.stdout)
        self.assertEqual(self.git(other, "tag", "-l", "v0.2.0"), "v0.2.0")
        self.assertEqual(self.git(other, "rev-parse", "HEAD"), head)


class TestOneVersionRule(_ReleaseRepo):
    """Backlog TJ-5832: one copy of the version rules,
    scripts/release-versions.sh, which scripts/release.sh sources, and with
    them the tripwire's read of the public releases (kit_evidence,
    TRIPWIRE_AFTER: TJ-5884), for which scripts/promote.sh sources it too;
    neither script holds a copy; run on one repository, the cut and the
    cancel name what its rules name."""

    LIB = REPO / "scripts" / "release-versions.sh"
    RULES = ("num_newer", "says_version", "version_commit", "cancelled_versions", "next_version",
             "kit_evidence")

    def lib(self, script, *args, stdin=""):
        r = subprocess.run(["bash", "-c", f". {self.LIB}\n{script}", "lib", *args], input=stdin,
                           capture_output=True, text=True, timeout=60, cwd=self.dev, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_neither_script_keeps_a_copy(self):
        lib = self.LIB.read_text(encoding="utf-8")
        for name in self.RULES:
            self.assertRegex(lib, rf"(?m)^{name}\(\) \{{", name)
        for script in ("release.sh", "promote.sh"):
            text = (REPO / "scripts" / script).read_text(encoding="utf-8")
            self.assertIn("\n. scripts/release-versions.sh\n", text, script)
            defined = set(re.findall(r"(?m)^\s*([a-z_]+)\(\) \{", text))
            self.assertEqual(defined & {*self.RULES, "next_patch"}, set(), script)
            self.assertNotRegex(text, r"(?m)^TRIPWIRE_AFTER=", script)
            self.assertNotIn("sort -V | tail", text, script)
            # The search itself, not only its name (backlog TJ-5864): no
            # `git log -G"^version = …"` of the script's own.
            self.assertNotRegex(text, r"-G\s*[\"']?\^version", script)
        self.assertRegex(lib, r"-G\s*[\"']?\^version")
        self.assertRegex(lib, r"(?m)^TRIPWIRE_AFTER=v\d+\.\d+\.\d+$")
        release = (REPO / "scripts" / "release.sh").read_text(encoding="utf-8")
        self.assertRegex(release, r"(?ms)^next_free\(\) \{.*?\| next_version\n\}")
        self.assertIn('next="$(next_free)"', release)      # the live check's failure names it too
        # (the prepare's check that the version commit is the last not landed)
        self.assertIn('VC="$(version_commit "$V" refs/remotes/origin/main..HEAD)"', release)

    def test_the_version_commit_over_a_range(self):
        """version_commit REF takes a range, BASE..TIP: the commits of TIP's
        line that BASE does not have, a take-back's passed over there too
        (the prepare's own search had no such pass, backlog TJ-5864)."""
        def commit(version, subject):
            (self.dev / "pyproject.toml").write_text(f'version = "{version}"\n')
            self.git(self.dev, "commit", "-q", "-am", subject)
            return self.git(self.dev, "rev-parse", "HEAD")

        ask = 'version_commit "$1" "$2"'
        landed = commit("0.2.0", "release v0.2.0")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.assertEqual(self.lib(ask, "0.2.0", "HEAD"), landed + "\n")
        self.assertEqual(self.lib(ask, "0.2.0", "refs/remotes/origin/main..HEAD"), "", "landed: not in the range")
        commit("0.1.0", "Take back the version lines of v0.2.0")
        again = commit("0.2.0", "release v0.2.0")
        (self.dev / "f.txt").write_text("work on top\n")
        self.git(self.dev, "add", "f.txt")
        self.git(self.dev, "commit", "-q", "-m", "work on top")
        self.assertEqual(self.lib(ask, "0.2.0", "refs/remotes/origin/main..HEAD"), again + "\n")
        self.assertEqual(self.lib(ask, "0.1.0", "refs/remotes/origin/main..HEAD"), "",
                         "a take-back is no version commit of the version it sets back")

    def test_the_prepare_finds_the_version_commit_as_the_cut_does(self):
        """Backlog TJ-5864, held by behaviour: the prepare's check that the
        version commit is the last commit not landed asks version_commit, so
        it passes over a cancel's commit as the cut does. Not landed: v0.2.0's
        version commit, then v0.2.1's, then a cancel of v0.2.1 (made by hand)
        that sets the lines back to 0.2.0. The prepare names v0.2.0's version
        commit and the two after it; its own search took the cancel's commit,
        the last one, for the version commit and went on."""
        def commit(version, subject, changelog=None):
            (self.dev / "pyproject.toml").write_text(f'version = "{version}"\n')
            if changelog:
                (self.dev / "CHANGELOG.md").write_text(changelog)
            self.git(self.dev, "commit", "-q", "-am", subject)
            return self.git(self.dev, "rev-parse", "HEAD")

        cl = (self.dev / "CHANGELOG.md").read_text()
        vc = commit("0.2.0", "release v0.2.0", cl.replace("## v0.1.0 (", "## v0.2.0 (2026-02-01)\n\n"
                                                          "- Second.\n\n## v0.1.0 (", 1))
        commit("0.2.1", "release v0.2.1")
        commit("0.2.0", "Cancel v0.2.1: never published; what it held goes to the next release")
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"the version commit of v0.2.0 ({vc[:9]}) is not the last commit on local main: "
                      "2 commit(s) follow it", r.stdout)
        self.assertIn('version = "0.1.0"', self.origin_version())

    def test_the_next_version(self):
        rows = (("", "v0.0.1"), ("v1.2.3\n", "v1.2.4"),
                ("v4.0.9\nv4.0.10\n", "v4.0.11"),          # by the numbers, not the text
                ("v0.30.1\nv3.3.0\n", "v3.3.1"), ("v10.0.0\nv9.99.99\n", "v10.0.1"),
                ("v4.00.3\n", "v4.00.4"), ("v1.0.009\n", "v1.0.10"),
                ("v1.2.3.4\nv9.0\nchannels-20261201T000000Z\nv\u0663.0.0\nv1.2.3\n", "v1.2.4"))
        for names, want in rows:
            with self.subTest(names=names):
                self.assertEqual(self.lib("next_version", stdin=names), want + "\n")
        text = ("# Changelog\n\n## Unreleased\n\n## v0.10.0 (cancelled)\n\nNot released.\n\n"
                "## v0.9.0 (2026-01-01)\n\n```\n## v5.0.0 (cancelled)\n```\n\n"
                " ## v6.0.0 (cancelled)\n## v7.0.0 (cancelled) \n")
        self.assertEqual(self.lib('cancelled_versions "$1"', text), "v0.10.0\nv5.0.0\n")

    def test_the_cut_and_the_cancel_name_what_the_rules_name(self):
        """One repository: a release v0.1.5 published, a cancelled version
        newer than every tag by its numbers (v0.10.0, not by its text), and
        v0.2.0 prepared, then cut, then cancelled: the cut tags the version
        commit `version_commit` names, and the cancel names the next free
        version `next_version` gives."""
        (self.dev / "f.txt").write_text("v0.1.5\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "work of v0.1.5")
        self.git(self.dev, "tag", "-a", "v0.1.5", "-m", "taxjson v0.1.5")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.1.5")
        self.git(self.dev, "push", "-q", str(self.public), "main", "v0.1.5")
        cl = (self.dev / "CHANGELOG.md").read_text()
        (self.dev / "CHANGELOG.md").write_text(cl.replace(
            "## v0.1.0 (", "## v0.10.0 (cancelled)\n\nNot released.\n\n## v0.1.0 (", 1))
        self.git(self.dev, "commit", "-q", "-am", "a version cancelled long ago")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.prepared()
        vc = self.lib('version_commit "$1" refs/remotes/origin/main', "0.2.0").strip()
        self.assertEqual(len(vc), 40)
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"== v0.2.0: the version commit is {vc[:9]} ", r.stdout)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)
        names = self.git(self.dev, "tag", "-l", "v*") + "\nv0.10.0\n"
        nxt = self.lib("next_version", stdin=names).strip()
        self.assertEqual(nxt, "v0.10.1")
        r = self.release("v0.2.0", "--cancel")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"The next release is {nxt}: scripts/release.sh {nxt} --prepare.", r.stdout)


class TestTheKitModelNamesItsRevision(unittest.TestCase):
    """Backlog TJ-5729: the model of the publisher in scripts/promote.sh and
    scripts/release.sh, and the tests' own (this module), name the publish
    kit revision they were read from, one revision, a tag and its full sha;
    and each rule copied from the kit cites the kit function it copies,
    "kit-v17: FILE FUNCTION", in the comment right above it (a function) or
    its docstring (a test helper). Fails when the revision or a cite goes."""

    REVISION = re.compile(r"(kit-v\d+) ([0-9a-f]{40})")
    CITE = r"\b{tag}: (?:publisher/publish|gate/gate)\.py [A-Za-z_][\w.]*"
    # The copied rules: their names in each script, and the tests' model.
    SHELL = {"promote.sh": ("rollbacks", "public_tags", "lane_unpublished", "named_after",
                            "lane_next", "lane_stated", "lane_date", "lane_refused", "lane_take"),
             "release.sh": ("lane_entry", "lane_history", "channels_known", "channels_said")}
    PYTHON = ("_kit_entry", "_kit_lane_history", "_kit_lane_check", "kit_needs", "kit_run", "kit_release")

    def revision(self, text, where):
        found = set(self.REVISION.findall(text))
        self.assertEqual(len(found), 1, f"{where}: one publish kit revision, a tag and its full sha")
        return found.pop()

    def test_one_revision_everywhere(self):
        mine = self.revision(KIT_REVISION, "KIT_REVISION")
        for script in self.SHELL:
            text = (REPO / "scripts" / script).read_text(encoding="utf-8")
            line = re.search(r"(?m)^# KIT_REVISION (.*)$", text)
            self.assertIsNotNone(line, f"scripts/{script}: no KIT_REVISION line")
            self.assertEqual(self.revision(line.group(1), script), mine, script)

    def test_the_publishers_recorded_kit_ref_is_the_revision_modelled(self):
        """Backlog TJ-5887: the publisher's kit_ref as it runs, the owner's
        answer, is recorded once (scripts/promote.sh PUBLISHER_KIT_REF, with
        the date it was recorded) and named in docs/releasing.md; both are
        the revision the scripts and this model read (KIT_REVISION). A later
        `kit update` of the publisher changes the record, and this test
        then wants the rules read again at that revision."""
        mine = self.revision(KIT_REVISION, "KIT_REVISION")
        text = (REPO / "scripts" / "promote.sh").read_text(encoding="utf-8")
        line = re.search(r"(?m)^# PUBLISHER_KIT_REF (.*)$", text)
        self.assertIsNotNone(line, "scripts/promote.sh: no PUBLISHER_KIT_REF line")
        self.assertEqual(self.revision(line.group(1), "PUBLISHER_KIT_REF"), mine)
        self.assertRegex(line.group(1), r"recorded \d{4}-\d{2}-\d{2}\)$")
        docs = " ".join((REPO / "docs" / "releasing.md").read_text(encoding="utf-8").split())
        self.assertIn(f"the publisher's `kit_ref` is {mine[0]} ({mine[1]})", docs)

    def test_each_copied_shell_rule_cites_the_kit(self):
        tag = self.revision(KIT_REVISION, "KIT_REVISION")[0]
        for script, names in self.SHELL.items():
            lines = (REPO / "scripts" / script).read_text(encoding="utf-8").split("\n")
            for name in names:
                with self.subTest(script=script, rule=name):
                    at = [i for i, ln in enumerate(lines) if ln.startswith(f"{name}() {{")]
                    self.assertEqual(len(at), 1, f"{script}: {name}() once")
                    i, block = at[0] - 1, []
                    while i >= 0 and lines[i].startswith("#"):
                        block.append(lines[i])
                        i -= 1
                    self.assertRegex("\n".join(block), self.CITE.format(tag=tag),
                                     f"{script}: {name}() cites no kit function")

    def test_each_copied_python_rule_cites_the_kit(self):
        tag = self.revision(KIT_REVISION, "KIT_REVISION")[0]
        for name in self.PYTHON:
            with self.subTest(rule=name):
                obj = globals().get(name) or getattr(TestPromote, name)
                self.assertRegex(" ".join((obj.__doc__ or "").split()), self.CITE.format(tag=tag),
                                 f"{name} cites no kit function")

    # The kit-v17 functions a cite may name, as read in its publisher/publish.py
    # and gate/gate.py (a rule's id, such as unpublished_tag, is no function:
    # the review of 2026-12-09).
    KIT_FUNCTIONS = {
        "publisher/publish.py": {"version", "Project.run", "Project.run_gate", "Project.lane_revs",
                                 "Project.release_tree", "Project.publish", "Project.releases",
                                 "Project.advance", "Project.unfinished", "Project.lane_passed",
                                 "Project.fast_lane", "Project.fast_lane_finish",
                                 "Project.fast_lane_published", "Project.tag_date"},
        "gate/gate.py": {"channel_check", "lane_paths", "entry_at", "copy_of", "lane_history",
                         "lane_keeps", "kept_entries", "lane_check"}}
    CITED = re.compile(r"kit-v\d+: ((?:publisher/publish|gate/gate)\.py) ([^;)]*)")

    def cites(self, text):
        """[(file, [names])] of each cite in a text: the parts of what follows
        the file, up to a ; or a ), that are one identifier each."""
        out = []
        for path, rest in self.CITED.findall(" ".join(text.split())):
            names = [p.strip() for p in rest.split(",") if re.fullmatch(r"[A-Za-z_][\w.]*", p.strip())]
            out.append((path, names))
        return out

    def test_each_cite_names_kit_functions(self):
        texts = {f"scripts/{s}": (REPO / "scripts" / s).read_text(encoding="utf-8")
                 for s in ("promote.sh", "release.sh", "release-versions.sh")}
        texts["this module"] = (_paths.TESTS / "features" / "install" / "test_release_channels.py").read_text(
            encoding="utf-8")
        for where, text in texts.items():
            found = self.cites(text)
            self.assertTrue(found, where)
            for path, names in found:
                with self.subTest(where=where, cite=f"{path} {names}"):
                    self.assertTrue(names, f"{where}: a cite of {path} names no function")
                    self.assertLessEqual(set(names), self.KIT_FUNCTIONS[path])

    def test_the_scripts_fast_lane_is_publish_tomls(self):
        """publish.toml's [fast_lane], which the kit reads (lane_paths,
        Project.lane_revs, channel_check's `want`), is the one the scripts
        assume: channels.json the one path, channels-* the tags, and no
        channel list (the gate then wants exactly the public file's
        channels, promote.sh lane_guards)."""
        import tomllib
        lane = tomllib.loads(unpublished_text(self, PUBLISH_TOML))["fast_lane"]
        self.assertEqual(lane["paths"], ["channels.json"])
        self.assertEqual(lane["tag_pattern"], "channels-*")
        self.assertNotIn("channels", lane)
        for script in ("promote.sh", "release.sh"):
            text = (REPO / "scripts" / script).read_text(encoding="utf-8")
            self.assertIn("git ls-remote origin 'refs/tags/channels-*'", text, script)

    def test_the_reading_finds_a_missing_cite_or_revision(self):
        self.assertEqual(self.REVISION.findall("kit-v17 722ac87d9bb6ddbe1cb1c4349f795528e937f92c"),
                         [("kit-v17", "722ac87d9bb6ddbe1cb1c4349f795528e937f92c")])
        self.assertEqual(self.REVISION.findall("kit-v17 722ac87d"), [])
        cite = self.CITE.format(tag="kit-v17")
        self.assertRegex("# (kit-v17: gate/gate.py channel_check)", cite)
        self.assertNotRegex("# (gate/gate.py channel_check)", cite)
        self.assertNotRegex("# (kit-v16: gate/gate.py channel_check)", cite)


# ------------------------------------------------------------ install.sh
class TestInstallerChannels(_Installer):
    def launcher(self, name):
        text = (self.bin / name).read_text()
        self.assertFalse((self.bin / name).is_symlink())
        self.assertIn("taxjson launcher of the default copy", text)
        return text

    def test_stable_by_default_then_follows_it(self):
        r = self.install()
        self.assertEqual(self.on(), "v0.2.0")
        self.assertIn("channel stable → release v0.2.0", r.stdout)
        self.assertEqual(self.remembered(), "stable")
        self.launcher("taxjson")
        self.launcher("tjs")
        self.set_origin_channels("v0.3.0")
        r = self.install()
        self.assertEqual(self.on(), "v0.3.0", "re-running follows stable")
        self.assertIn("channel stable → release v0.3.0", r.stdout)
        # The release it was on stays installed beside the new one.
        self.assertTrue((self.copy("v0.2.0") / "bin" / "tjs").is_file())

    def test_beta_latest_flag_and_env(self):
        self.install("--channel", "beta")
        self.assertEqual((self.on(), self.remembered()), ("v0.3.0", "beta"))
        self.install()                                   # remembered
        self.assertEqual(self.on(), "v0.3.0")
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        self.install(TAXJSON_CHANNEL="latest")
        self.assertEqual((self.on(), self.remembered()), ("v0.4.0", "latest"))
        # The pre-channels name of `latest`.
        self.install(TAXJSON_CHANNEL="release")
        self.assertEqual(self.remembered(), "latest")
        # The flag wins over the environment.
        r = self.install("--channel=beta", TAXJSON_CHANNEL="latest")
        self.assertEqual(self.remembered(), "beta")
        self.assertIn("newer than beta (v0.3.0) — staying", r.stdout)

    def test_never_backwards_but_a_version_goes_back(self):
        self.install("--channel", "latest")
        self.assertEqual(self.on(), "v0.3.0")
        r = self.install("--channel", "stable")
        self.assertEqual(self.on(), "v0.3.0", "a channel never goes back")
        self.assertIn("on v0.3.0, newer than stable (v0.2.0)", r.stdout)
        self.assertEqual(self.remembered(), "stable")
        # A release named goes back, once: it is never remembered as the
        # channel, so the next run follows stable again.
        r = self.install("--channel", "0.1.0")
        self.assertEqual((self.on(), self.remembered()), ("v0.1.0", "stable"))
        self.assertIn("release v0.1.0 (named: the stable channel stays",
                      r.stdout)
        self.install()
        self.assertEqual(self.on(), "v0.2.0")

    def test_there_is_no_dev_channel(self):
        for args, env in ((("--channel", "dev"), {}),
                          ((), {"TAXJSON_CHANNEL": "dev"})):
            with self.subTest(args=args, env=env):
                r = self.install(*args, ok=False, **env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("There is no dev channel any more", r.stderr)
                self.assertIn("--channel latest", r.stderr)
                self.assertFalse(self.versions.exists())
        self.install("--channel", "stable")
        self.assertEqual(self.on(), "v0.2.0")

    def test_no_channels_json_takes_the_newest(self):
        self.git(self.dev, "rm", "-q", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "no channels")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.install()
        self.assertEqual(self.on(), "v0.3.0")
        self.assertIn("names no stable release yet", r.stdout)

    def test_refusals(self):
        r = self.install("--channel", "nightly", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown channel 'nightly'", r.stderr)
        self.assertFalse(self.versions.exists(), "refused before reading")
        r = self.install("--channel", ok=False)
        self.assertEqual(r.returncode, 2)
        r = self.install("--channel", "v9.9.9", ok=False)
        self.assertIn("There is no release v9.9.9", r.stderr)
        # A lightweight tag, and an annotated one off main's history.
        self.git(self.dev, "tag", "v0.5.0")
        self.git(self.dev, "checkout", "-q", "--orphan", "side")
        (self.dev / "g.txt").write_text("x\n")
        self.git(self.dev, "add", "g.txt")
        self.git(self.dev, "commit", "-q", "-m", "side")
        self.git(self.dev, "tag", "-a", "v0.6.0", "-m", "taxjson v0.6.0")
        self.git(self.dev, "push", "-q", "origin", "v0.5.0", "v0.6.0")
        r = self.install("--channel", "v0.5.0", ok=False)
        self.assertIn("not an annotated release tag", r.stderr)
        r = self.install("--channel", "latest", ok=False)
        self.assertIn("latest names v0.6.0, which is not an annotated "
                      "release tag on the main branch's history", r.stderr)
        self.assertFalse(self.chfile.exists(), "a refusal remembers nothing")
        self.assertIsNone(self.on())

    def test_dry_run_and_a_version_keeps_the_channel(self):
        r = self.install("--channel", "beta", TAXJSON_DRY_RUN="1")
        self.assertIn("channel beta → release v0.3.0", r.stdout)
        self.assertIn("(dry run: nothing was built or changed)", r.stdout)
        self.assertFalse(self.chfile.exists())
        self.assertFalse((self.bin / "taxjson").exists())
        self.install()
        # On an existing install, a dry run changes nothing either: the
        # releases are read into a temporary folder.
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        r = self.install("--channel", "latest", TAXJSON_DRY_RUN="1")
        self.assertIn("channel latest → release v0.4.0", r.stdout)
        self.assertEqual((self.on(), self.remembered()), ("v0.2.0", "stable"))
        self.assertNotIn("v0.4.0", self.git(
            self.versions / ".repo", "for-each-ref", "refs/tags"))
        self.install("--version", "v0.3.0")
        self.assertEqual((self.on(), self.remembered()), ("v0.3.0", "stable"))

    def test_dry_run_creates_no_install(self):
        """With no install yet, a dry run reads the releases into a
        temporary folder: the versions folder is not created, and
        nothing of the reading is left behind."""
        tmp = self.d / "tmp"
        tmp.mkdir()
        r = self.install("--channel", "beta", TAXJSON_DRY_RUN="1",
                         TMPDIR=str(tmp))
        self.assertIn("channel beta → release v0.3.0", r.stdout)
        self.assertIn("v0.3.0 would be built", r.stdout)
        self.assertFalse(self.versions.exists(), "a dry run makes nothing")
        self.assertFalse(self.versions.parent.exists(), "nor the parent")
        self.assertEqual(list(tmp.iterdir()), [], "temporary mirror removed")
        self.assertFalse(self.chfile.exists())
        self.assertFalse((self.bin / "taxjson").exists())

    def test_help(self):
        r = self.install("--help")
        self.assertIn("--channel stable|beta|latest | --version vX.Y.Z",
                      r.stdout)
        # taxjson-fetch is installed by default: the help names the
        # opt-out, and --with-fetch (old command lines) is still known.
        self.assertIn("--without-fetch", r.stdout)
        self.assertIn("--with-fetch", r.stdout)

    def test_launchers_only_where_they_are_its_own(self):
        """Another program's `taxjson` / `tjs` is left alone (security
        review L7), a link or a file; the installer's own launchers, and
        a link an older install left, are written."""
        self.bin.mkdir()
        other = self.d / "other-taxjson"
        other.write_text("#!/bin/sh\n")
        (self.bin / "taxjson").symlink_to(other)
        (self.bin / "tjs").symlink_to(other)
        r = self.install()
        self.assertEqual(os.readlink(self.bin / "taxjson"), str(other))
        self.assertEqual(os.readlink(self.bin / "tjs"), str(other))
        self.assertIn("is not taxjson's", r.stdout)
        self.assertEqual(self.on(), "v0.2.0")
        # A plain file is left alone too (it used to stop the install).
        (self.bin / "taxjson").unlink()
        (self.bin / "taxjson").write_text("#!/bin/sh\n")
        self.install()
        self.assertEqual((self.bin / "taxjson").read_text(), "#!/bin/sh\n")
        # A stale link into the place of an older install (its folder
        # gone) is the installer's: the launcher takes its place.
        (self.bin / "taxjson").unlink()
        (self.bin / "taxjson").symlink_to(self.inst / "venv" / "bin" / "gone")
        self.install()
        self.launcher("taxjson")
        # Its own launcher is kept as it is, and written again when gone.
        (self.bin / "tjs").unlink()
        self.install()
        self.assertEqual(self.launcher("tjs").count("launcher-api"), 1)


# ------------------------------------------------------- the CLI verbs
class TestChannelsCommand(_Repos):
    def setUp(self):
        super().setUp()
        # 22 more releases so the default page (20) leaves some out.
        for i in range(22):
            self.git(self.dev, "tag", "-a", f"v0.0.{i + 1}", "-m",
                     f"taxjson v0.0.{i + 1}", "HEAD~3")
        self.git(self.dev, "push", "-q", "origin", "--tags")
        self.prod = self.d / "prod"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.prod))
        self.git(self.prod, "checkout", "-q", "v0.2.0")
        self.home = self.d / "home"
        (self.home / ".config" / "taxjson").mkdir(parents=True)
        (self.home / ".config" / "taxjson" / "channel").write_text("stable\n")

    def cli(self, *args, **env):
        e = dict(GIT_ENV, PATH=self.path, PYTHONPATH=str(SRC), HOME=str(self.home),
                 TAXJSON_DEV_DIR=str(self.dev),
                 TAXJSON_PROD_DIR=str(self.prod))
        e.update(env)
        return subprocess.run([sys.executable, "-m",
                               "taxjson.bin.taxjson_run", *args],
                              capture_output=True, text=True, env=e,
                              cwd=self.d, stdin=subprocess.DEVNULL)

    def test_json_shape(self):
        # A newer stable on the public repo than the local main knows
        # (the publisher copied it there): the fetch brings it in, and the
        # page shows what installers read.
        other = self.d / "other"
        self.git(self.d, "clone", "-q", str(self.public), str(other))
        (other / "channels.json").write_text(_channels_json("v0.3.0"))
        self.git(other, "commit", "-q", "-am", "Update channels")
        self.git(other, "push", "-q", "origin", "main")
        r = self.cli("channels", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual(set(st), {
            "schema_version", "source", "source_kind", "online",
            "offline_reason", "channels_file", "channels", "this_box",
            "problems", "releases", "total"})
        # The --json contract (lib/json_contract): its number, from the registry.
        self.assertEqual(st["schema_version"], SCHEMAS["channels"])
        self.assertTrue(st["online"])
        self.assertEqual(st["source_kind"], "development checkout")
        self.assertEqual(st["channels"], {"stable": "v0.3.0",
                                          "beta": "v0.3.0",
                                          "latest": "v0.3.0"})
        self.assertEqual(st["channels_file"], "channels.json on public/main")
        box = st["this_box"]
        self.assertEqual((box["installed"], box["release"], box["channel"]),
                         (True, "v0.2.0", "stable"))
        self.assertEqual(st["total"], 25)
        self.assertEqual(len(st["releases"]), 20)
        first = st["releases"][0]
        self.assertEqual(set(first), {"tag", "date", "subject", "marks"})
        self.assertEqual(first["tag"], "v0.3.0")
        self.assertEqual(first["marks"], ["stable", "beta", "latest"])
        self.assertEqual(first["subject"], "Feature 2 (+1 more)")
        self.assertEqual(st["releases"][1]["marks"], ["this-box"])
        self.assertEqual(st["problems"], [])
        r = self.cli("channels", "all", "--json")
        self.assertEqual(len(json.loads(r.stdout)["releases"]), 25)

    def test_offline_and_text(self):
        r = self.cli("channels", TAXJSON_OFFLINE="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(offline — showing what this clone already knows",
                      r.stdout)
        self.assertIn("  stable:    v0.2.0", r.stdout)
        self.assertIn("this box:  v0.2.0", r.stdout)
        self.assertIn("←stable", r.stdout)
        self.assertIn("5 older — tjs channels all", r.stdout)
        # An unreachable remote is "offline" too, never an error.
        self.git(self.dev, "remote", "set-url", "origin",
                 str(self.d / "gone.git"))
        r = self.cli("channels", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertFalse(st["online"])
        self.assertTrue(st["offline_reason"])

    def test_reads_the_production_copy_without_a_dev_checkout(self):
        # The package's own checkout counts as the development checkout
        # unless it IS the production copy.
        r = self.cli("channels", "--json", "--offline", TAXJSON_DEV_DIR="",
                     TAXJSON_PROD_DIR=str(REPO))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["source_kind"],
                         "production copy")

    def test_promote_refuses_without_a_dev_checkout(self):
        r = self.cli("promote", "v0.3.0", TAXJSON_DEV_DIR="",
                     TAXJSON_PROD_DIR=str(REPO))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("is for the machine taxjson is developed on",
                      r.stderr)
        self.assertIn("To update this machine: tjs upgrade", r.stderr)
        r = self.cli("promote", TAXJSON_DEV_DIR=str(self.d / "nowhere"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("is not a git checkout", r.stderr)

    def test_promote_defaults_to_what_this_box_runs(self):
        r = subprocess.run(
            [sys.executable, "-m", "taxjson.bin.taxjson_run", "promote",
             "beta"], capture_output=True, text=True, input="y\n",
            cwd=self.d, env=dict(GIT_ENV, PATH=self.path, PYTHONPATH=str(SRC),
                                 HOME=str(self.home),
                                 TAXJSON_DEV_DIR=str(self.dev),
                                 TAXJSON_PROD_DIR=str(self.prod)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("promoting what this machine runs: v0.2.0", r.stdout)
        self.assertEqual(self.origin_channels()["beta"], "v0.2.0")

    def test_deploy_is_retired_and_names_the_upgrade(self):
        # Refused wherever it is typed, with or without a release, a
        # development checkout or not: nothing is run or changed.
        before = self.git(self.prod, "rev-parse", "HEAD")
        for args, env, line in (
                ((), {}, "tjs upgrade vX.Y.Z"),
                (("0.1.0",), {}, "tjs upgrade v0.1.0"),
                # (never a line that would be refused in its turn)
                (("v1",), {}, "tjs upgrade vX.Y.Z"),
                ((), {"TAXJSON_DEV_DIR": "", "TAXJSON_PROD_DIR": str(REPO)},
                 "tjs upgrade vX.Y.Z")):
            with self.subTest(args=args, env=env):
                r = self.cli("deploy", *args, **env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("tjs deploy is retired", r.stderr)
                self.assertIn(f"That release, now, the channel kept: {line}",
                              r.stderr)
                self.assertIn("tjs upgrade latest", r.stderr)
                self.assertEqual(r.stdout, "")
        self.assertEqual(self.git(self.prod, "rev-parse", "HEAD"), before)
        self.assertEqual((self.home / ".config" / "taxjson" / "channel")
                         .read_text().strip(), "stable")
        self.assertFalse((self.home / ".local").exists())


class TestReleaseGroup(unittest.TestCase):
    def test_release_verbs_are_grouped_and_country_free(self):
        from taxjson.cli.parser import _COMMAND_GROUPS
        from taxjson.lib.country import COMMAND_COUNTRY
        groups = dict(_COMMAND_GROUPS)
        self.assertEqual(groups["Maintainer"],
                         ("channels", "deploy", "parser-check", "promote"))
        for c in groups["Maintainer"]:
            self.assertNotIn(c, COMMAND_COUNTRY)

    def test_channels_sh_runs_the_same_page(self):
        r = subprocess.run(["bash", str(REPO / "scripts" / "channels.sh"),
                            "--offline", "--json"], capture_output=True,
                           text=True, env=dict(GIT_ENV,
                                               PYTHON=sys.executable))
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual(st["source"], str(REPO.resolve()))
        self.assertFalse(st["online"])


if __name__ == "__main__":
    unittest.main()
