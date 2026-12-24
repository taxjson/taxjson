"""scripts/check-consistency.sh on made-up repositories.

TJ-5611: channel tags cannot hide or impersonate a release at HEAD.
TJ-5640: channels.json's beta is never older than its stable (version
order, not string order); the one pair main held when the rule came in
passes only as it is.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git and bash required")
class TestConsistencyReleaseTags(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = dict(os.environ, PYTHON=sys.executable,
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Synthetic", GIT_AUTHOR_EMAIL="test@example.com",
                        GIT_COMMITTER_NAME="Synthetic", GIT_COMMITTER_EMAIL="test@example.com")
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            self.env.pop(key, None)
        files = {
            "install.sh": "#!/bin/bash\n",
            "setup.sh": "#!/bin/bash\n",
            "scripts/hooks/pre-push": "#!/bin/bash\n",
            "pyproject.toml": 'version = "1.2.3"\n',
            "packages/taxjson-fetch/pyproject.toml": 'version = "1.2.3"\n',
            "CHANGELOG.md": "## Unreleased\n",
            "channels.json": "{}\n",
            "src/taxjson/__init__.py": "",
            "src/taxjson/lib/__init__.py": "",
        }
        for name in ("scripts/check-consistency.sh", "src/taxjson/lib/channels.py"):
            files[name] = (_paths.REPO / name).read_text()
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "synthetic release")

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def check(self):
        return subprocess.run(["bash", "scripts/check-consistency.sh"], cwd=self.root,
                              env=self.env, text=True, capture_output=True, timeout=30)

    def test_untagged_commit_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_channel_and_release_shaped_nonrelease_tags_are_ignored(self):
        for tag in ("channels-20261203T033530Z", "v1.2.3-preview", "vnotes"):
            self.git("tag", "-a", tag, "-m", "metadata")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_release_passes_beside_annotated_channel_tag(self):
        self.git("tag", "v1.2.3")
        self.git("tag", "-a", "channels-20261203T033530Z", "-m", "metadata")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("version 1.2.3 = v1.2.3", result.stdout)

    def test_wrong_release_cannot_hide_behind_matching_release_or_channel(self):
        self.git("tag", "-a", "v1.2.4", "-m", "wrong version")
        self.git("tag", "-a", "v1.2.3", "-m", "matching version")
        self.git("tag", "-a", "channels-20261203T033530Z", "-m", "metadata")
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HEAD is tagged v1.2.4 but pyproject.toml says 1.2.3", result.stdout)

    def test_a_cancelled_heading_is_no_heading_of_the_version(self):
        # Backlog TJ-5830: "## v1.2.3 (cancelled)" (scripts/release.sh
        # --cancel) is no section of v1.2.3: with no "## Unreleased" either,
        # the CHANGELOG lacks the version's heading.
        cl = self.root / "CHANGELOG.md"
        for text, ok in (("## v1.2.3 (cancelled)\n\nNot released.\n", False),
                         ("## v1.2.3 (cancelled)\n\nNot released.\n\n## v1.2.3 (2026-01-02)\n", True),
                         ("## Unreleased\n\n## v1.2.3 (cancelled)\n\nNot released.\n", True)):
            with self.subTest(text=text):
                cl.write_text(text)
                result = self.check()
                self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
                if not ok:
                    self.assertIn("CHANGELOG.md lacks '## Unreleased' or '## v1.2.3'", result.stdout)

    # ------------------------------------------------ TJ-5640: the order
    def channels(self, **chans):
        (self.root / "channels.json").write_text(json.dumps(chans, indent=2) + "\n")

    def test_beta_older_than_stable_is_refused(self):
        for stable, beta in (("v1.2.3", "v1.2.2"), ("v1.2.3", "v0.30.1"),
                             ("v4.0.10", "v4.0.9"), ("v3.3.0", "v0.30.0"),
                             ("v3.3.1", "v0.30.1"), ("v10.0.0", "v9.99.99")):
            with self.subTest(stable=stable, beta=beta):
                self.channels(stable=stable, beta=beta)
                result = self.check()
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"channels.json: beta ({beta}) is older than stable "
                              f"({stable}) — beta is never older than stable",
                              result.stderr)
                self.assertIn(f"scripts/promote.sh {stable} beta", result.stderr)

    def test_version_order_not_string_order(self):
        # "v4.0.10" < "v4.0.9" and "v0.30.1" > "v10.0.0" as strings.
        for stable, beta in (("v4.0.9", "v4.0.10"), ("v0.30.1", "v3.3.0"),
                             ("v9.0.0", "v10.0.0"), ("v4.0.2", "v4.0.2")):
            with self.subTest(stable=stable, beta=beta):
                self.channels(stable=stable, beta=beta)
                result = self.check()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("channels.json names", result.stdout)

    def test_a_channel_left_out_has_no_order(self):
        for chans in ({"stable": "v1.2.3"}, {"beta": "v0.1.0"}, {}):
            with self.subTest(chans=chans):
                self.channels(**chans)
                result = self.check()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_promote_passes_at_each_step_and_beta_left_behind_does_not(self):
        # What main's channels.json held before the rule (beta far behind):
        # refused.
        self.channels(stable="v3.3.0", beta="v0.30.1")
        self.assertEqual(self.check().returncode, 1)
        # Promotes pass at each step (beta first, then stable).
        for stable, beta in (("v3.3.0", "v4.0.0"), ("v3.3.0", "v4.0.2"),
                             ("v4.0.2", "v4.0.2")):
            self.channels(stable=stable, beta=beta)
            self.assertEqual(self.check().returncode, 0, (stable, beta))
        # A promote of stable alone, beta left behind: refused.
        self.channels(stable="v4.0.2", beta="v0.30.1")
        self.assertEqual(self.check().returncode, 1)

    def test_a_channels_json_that_does_not_parse_is_refused(self):
        (self.root / "channels.json").write_text('{"stable": "v1.2.3", "gamma": "v1.2.3"}\n')
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("channels.json: unknown channel 'gamma'", result.stderr)

    def test_every_release_named_must_be_a_tag(self):
        self.git("tag", "-a", "v1.2.3", "-m", "a release")
        self.channels(stable="v1.2.3", beta="v1.2.4")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("channels.json names v1.2.4, but there is no such tag", result.stdout)
