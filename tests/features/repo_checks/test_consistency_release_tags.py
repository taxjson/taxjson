"""TJ-5611: channel tags cannot hide or impersonate a release at HEAD."""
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
