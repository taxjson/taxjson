"""The Ctrl-C test of a console script sends its signal when its child is
ready, however slowly the child starts (TJ-1409).

`TestTopLevel.test_ctrl_c_in_a_console_script`
(tests/features/cli/test_one_line_errors_and_consistent_exit_codes.py) once
slept a fixed 1.5 seconds and then sent SIGINT. Under a loaded gate the child
had not started by then: it died of the signal with nothing said, and the
test failed with `b'interrupted' not found in b''`. The test now waits for
the child's `ready` line (TJ-5648). Here it runs with an interpreter that
takes three seconds to start, twice the old sleep: a test that waits for its
child passes whatever the delay, one that sleeps a shorter fixed time fails.

The test is run by its id in a child process, as tests/test_temp_isolation.py
runs the ones it names, with `sys.executable` set to the slow launcher before
the test module loads. Nothing here is taxjson's data: the launcher is a
two-line shell script in a folder of its own.
"""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths

_TEST = ("features.cli.test_one_line_errors_and_consistent_exit_codes."
         "TestTopLevel.test_ctrl_c_in_a_console_script")
# Seconds the launcher waits before it starts Python: past the 1.5 the test
# once slept, so a signal sent on a timer finds no interpreter yet.
_START_DELAY = 3
# The child: the test alone, every interpreter it starts being the launcher.
# What it ran and how it ended goes to stdout, unittest's report to stderr.
_RUN_IT = ("import sys, unittest\n"
           "sys.executable = sys.argv[1]\n"
           "import _hermetic\n"
           "result = unittest.TextTestRunner(stream=sys.stderr).run(\n"
           "    unittest.defaultTestLoader.loadTestsFromName(sys.argv[2]))\n"
           "print(result.testsRun, len(result.failures), len(result.errors),\n"
           "      len(result.skipped))\n")


class TestTheCtrlCTestWaitsForItsChild(unittest.TestCase):
    def test_it_passes_when_the_child_starts_slowly(self):
        with tempfile.TemporaryDirectory() as td:
            slow = Path(td) / "slow-start"
            slow.write_text(f"#!/bin/sh\nsleep {_START_DELAY}\n"
                            f"exec {shlex.quote(sys.executable)} \"$@\"\n",
                            encoding="utf-8")
            slow.chmod(0o755)
            r = subprocess.run([sys.executable, "-c", _RUN_IT, str(slow), _TEST],
                               cwd=_paths.TESTS, env=dict(os.environ),
                               capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=900)
        # One test ran; no failure, error or skip.
        self.assertEqual(r.stdout.split(), ["1", "0", "0", "0"], r.stderr[-3000:])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
