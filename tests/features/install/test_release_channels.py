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
import subprocess
import sys
import unittest
from _support.release_channel_repos import REPO, GIT_ENV, _channels_json, _Repos, _Installer
from taxjson.lib import channels as ch
from taxjson.lib.json_contract import SCHEMAS

SRC = REPO / "src"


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
                ('{"stable": 3}', "must name a release")):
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

    def test_the_repos_channels_json(self):
        """channels.json on this branch parses; every release it names is
        a tag (when this clone has tags)."""
        got = ch.parse_channels((REPO / "channels.json").read_text())
        self.assertEqual(set(got), {"stable", "beta"})
        r = subprocess.run(["git", "-C", str(REPO), "tag", "-l", "v*"],
                           capture_output=True, text=True)
        if r.returncode or not r.stdout.strip():
            self.skipTest("no release tags in this clone")
        tags = set(r.stdout.split())
        for name, tag in got.items():
            self.assertIn(tag, tags, name)


# ------------------------------------------------------------ promote.sh
class TestPromote(_Repos):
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
            out[name] = (self.git(self.dev, "rev-parse", f"{name}^{{commit}}"),
                         self.git(self.dev, "tag", "-l", "--format=%(contents)",
                                  name).strip())
        return out

    def test_forward_commits_channels_json_and_pushes(self):
        self.git(self.dev, "tag", "-a", "v0.4.0", "-m", "taxjson v0.4.0")
        self.git(self.dev, "push", "-q", "origin", "v0.4.0")
        self.publish("v0.4.0")
        (self.dev / "f.txt").write_text("staged, not promoted\n")
        self.git(self.dev, "add", "f.txt")
        tags = self.git(self.dev, "tag", "-l")
        # GitHub's CI is not reachable here (the gate itself is tested in
        # features.install.test_release_promote_and_secret_safeguards); the override says so loudly.
        r = self.promote("v0.4.0", env={"TAXJSON_PROMOTE_IGNORE_CI": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CI NOT checked", r.stderr)
        self.assertIn("stable → v0.4.0", r.stdout)
        self.assertEqual(self.origin_channels(),
                         {"stable": "v0.4.0", "beta": "v0.3.0"})
        msg = self.git(self.dev, "log", "-1", "--format=%B", "origin/main")
        self.assertEqual(msg, "Promote v0.4.0 to stable")      # no trailers
        files = self.git(self.dev, "show", "--name-only", "--format=",
                         "origin/main")
        self.assertEqual(files, "channels.json")               # only it
        # No release tag; one fast-lane tag on the promote commit asks the
        # publisher to copy channels.json to the public repo.
        lane = self.fast_lane_tags()
        self.assertEqual([v for v in lane.values()],
                         [(self.git(self.dev, "rev-parse", "origin/main"),
                           "tjs channels: stable → v0.4.0")])
        self.assertRegex(next(iter(lane)), r"^channels-\d{8}T\d{6}Z$")
        self.assertIn("asked the publisher for stable → v0.4.0", r.stdout)
        self.assertEqual(set(self.git(self.dev, "tag", "-l").split())
                         - set(lane), set(tags.split()))
        # beta, with trailers from the environment only.
        r = self.promote("0.4.0", "beta", env={
            "TAXJSON_PROMOTE_IGNORE_CI": "1",
            "TAXJSON_PROMOTE_TRAILERS": "Co-Authored-By: Pat <p@example.com>"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.origin_channels()["beta"], "v0.4.0")
        msg = self.git(self.dev, "log", "-1", "--format=%B", "origin/main")
        self.assertEqual(msg, "Promote v0.4.0 to beta\n\n"
                              "Co-Authored-By: Pat <p@example.com>")
        self.assertEqual(len(self.fast_lane_tags()), 2)
        # Again: the fast lane is already asked for.
        r = self.promote("v0.4.0", "beta")
        self.assertEqual(r.returncode, 0)
        self.assertIn("already points at v0.4.0", r.stdout)
        self.assertIn("waiting for the publisher", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)
        # Once the publisher has copied channels.json, nothing to do.
        self.publish("origin/main:refs/heads/main")
        r = self.promote("v0.4.0", "beta")
        self.assertEqual(r.returncode, 0)
        self.assertIn("beta points at v0.4.0 on the public repo", r.stdout)
        self.assertEqual(len(self.fast_lane_tags()), 2)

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
