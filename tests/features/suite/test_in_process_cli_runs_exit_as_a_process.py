"""The one in-process CLI runner, tests/_support/cli_inproc.py (audit N2,
2026-12-04): `tjs` through taxjson.cli.main.main(), the console script's
entry point, its exit read as a process reads it.

Six test modules kept a runner of their own; two called `_main()`, which
skips main's top-level handling, and read the exit code as raised: a
refusal (lib/out.fail's SystemExit with its message) came back as the
message, not 1. Nineteen helpers ran a stand-alone tool's main() and
read its SystemExit themselves, thirteen of them as raised (the re-read
of 2026-12-05 and its review): `tool_inproc` reads it now.
tests/test_test_layout.py holds the private runners at none. Synthetic:
an empty folder, no project, made-up mains."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_command_runs import _tjs
from _support.cli_inproc import exit_code, inproc, tool_inproc

from taxjson.cli import main as cli_main
from taxjson.pipeline import run_state


class TestTheExitAsTheInterpreterReadsIt(unittest.TestCase):
    def test_none_an_int_and_a_message(self):
        err = io.StringIO()
        self.assertEqual([exit_code(c, err) for c in (None, 0, 2, 130)], [0, 0, 2, 130])
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(exit_code("Error: a made-up refusal", err), 1)
        self.assertEqual(err.getvalue(), "Error: a made-up refusal\n")

    def test_a_refusal_ends_as_the_console_script_does(self):
        # `tjs gains` outside a project: out.fail's message (a SystemExit
        # whose code is the text) and exit 1, the bytes the console script
        # gives in a child process.
        with tempfile.TemporaryDirectory() as d:
            child = _tjs(Path(d), "gains")
            got = inproc(d, "gains", env={"TAXJSON_WIDTH": "0"})
        self.assertEqual(got, (child.returncode, child.stdout, child.stderr))
        self.assertEqual(got[0], 1)
        self.assertIn("no taxjson.toml in", got[2])


class TestThroughMain(unittest.TestCase):
    def test_the_command_runs_under_main(self):
        # main(), not _main(): the command runs with run_state.in_main set
        # (a nested command's own name, the once-only warnings said afresh).
        seen = []
        with mock.patch.object(cli_main, "_main", lambda: seen.append(run_state.in_main)):
            self.assertEqual(inproc(".", "gains"), (0, "", ""))
        self.assertEqual(seen, [True])
        self.assertFalse(run_state.in_main)

    def test_stdin_is_at_its_end_unless_given(self):
        # Never a developer's terminal: a prompt reads EOF, as under the
        # suite runner's /dev/null.
        read = []
        with mock.patch.object(cli_main, "_main", lambda: read.append(sys.stdin.read())):
            inproc(".", "gains")
            inproc(".", "gains", stdin="y\n")
        self.assertEqual(read, ["", "y\n"])


class TestATool(unittest.TestCase):
    """A stand-alone tool's main(): what `sys.exit(main())` gives a process,
    of the value it returns or the SystemExit it raises."""

    def test_its_exit_as_the_console_script_gives_it(self):
        def returns(code):
            def main(argv):
                print("out", argv)
                return code
            return main

        def raises(code):
            def main(argv):
                print("said", file=sys.stderr)
                raise SystemExit(code)
            return main
        self.assertEqual(tool_inproc(returns(None), ["a"]), (0, "out ['a']\n", ""))
        self.assertEqual(tool_inproc(returns(3), ()), (3, "out []\n", ""))
        self.assertEqual(tool_inproc(raises(2), ()), (2, "", "said\n"))
        self.assertEqual(tool_inproc(raises(None), ()), (0, "", "said\n"))
        # A refusal's message: 1, and the text on stderr (it came back as
        # the code, a string, from the helpers' own runners).
        self.assertEqual(tool_inproc(raises("taxjson-x: error: refused"), ()),
                         (1, "", "said\ntaxjson-x: error: refused\n"))

    def test_argv_given_or_read_from_sys_argv(self):
        seen = []

        def main(argv=None):
            seen.append((argv, list(sys.argv), sys.stdin.read()))
        before = list(sys.argv)
        tool_inproc(main, ["x", "--y"])
        tool_inproc(main, ["x"], prog="taxjson-x", stdin="z\n")
        self.assertEqual(seen, [(["x", "--y"], before, ""), (None, ["taxjson-x", "x"], "z\n")])
        self.assertEqual(sys.argv, before)

    def test_a_stream_of_the_callers_is_written_to(self):
        class Tty(io.StringIO):
            def isatty(self):
                return True
        tty = Tty()
        self.assertEqual(tool_inproc(lambda argv: print(sys.stdout.isatty()), (), stdout=tty),
                         (0, "True\n", ""))


if __name__ == "__main__":
    unittest.main()
