"""The live installer check is a script a hosted machine runs, not this
suite: it needs the network and builds releases with the real pip. Here
only what can be held without either: the script parses, refuses a
wrong line before it does anything, and its workflow runs it on hosted
Linux and macOS machines of the public repository alone.
"""
import subprocess
import unittest

from _paths import REPO

SCRIPT = REPO / "scripts" / "live_install_check.sh"
WORKFLOW = REPO / ".github" / "workflows" / "live-install.yml"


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
        self.assertIn("--installer", r.stderr)
        self.assertIn("--before", r.stderr)

    def test_an_option_without_its_value_is_refused(self):
        self.assertEqual(self.run_it("--release").returncode, 2)

    def test_a_release_that_is_not_one_is_refused_before_anything_runs(self):
        for flag in ("--release", "--other", "--before"):
            r = self.run_it(flag, "main")
            self.assertEqual(r.returncode, 2, flag)
            self.assertIn("not a release (vX.Y.Z): main", r.stderr, flag)
            self.assertNotIn("scratch folder", r.stderr, flag)

    def test_it_never_passes_the_callers_settings_or_home_on(self):
        text = SCRIPT.read_text()
        self.assertIn('env -i HOME="$h"', text)
        self.assertNotIn("$HOME", text)

    def test_the_workflow_runs_it_on_hosted_machines_of_the_public_repo(self):
        wf = WORKFLOW.read_text()
        self.assertIn("if: github.repository == 'taxjson/taxjson'", wf)
        self.assertIn("os: [ubuntu-24.04, macos-15]", wf)
        self.assertIn("scripts/live_install_check.sh", wf)
        self.assertNotIn("pull_request", wf)


if __name__ == "__main__":
    unittest.main()
