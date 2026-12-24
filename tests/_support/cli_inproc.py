"""The CLI in this process: one runner for every test module (audit N2).

`inproc(root, *argv)` runs `tjs -C ROOT ARGV` through
taxjson.cli.main.main(), the console script's entry point, never
`_main()`: main's top-level handling runs as in a process (Ctrl-C, a
closed pipe, `run_state.in_main`, the once-only warnings said afresh, the
command log). `tool_inproc(main, argv)` runs a stand-alone tool's main()
(taxjson-audit, taxjson-form-export, ...) the same way. Each returns
(exit code, stdout, stderr), the exit code read as the interpreter reads
`sys.exit(main())` (`exit_code`): of the value main returns or the
SystemExit it raises, None is 0, an int is itself, anything else (a
refusal's message) is 1, its text written to stderr. A test module patches
what it needs around the call; it does not keep a runner of its own, nor
read a main()'s SystemExit itself (tests/test_test_layout.py, by
scripts/check_architecture.py's `cli_runners`).

Shared from: six modules' own `_inproc` (TJ-5630's runner half); nineteen
helpers (four of them in tests/_support/) that ran a tool's main() and
read its SystemExit themselves, thirteen of them as raised: a refusal's
message as the code (the re-read of 2026-12-05, finding 3, and its review)
"""
import contextlib
import io
import os
import sys
from unittest import mock


def exit_code(code, stderr) -> int:
    """The exit status a process gets from `SystemExit(code)`: None 0, an
    int itself, any other value 1, its text written to STDERR (as the
    interpreter prints it)."""
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    stderr.write(f"{code}\n")
    return 1


def tool_inproc(main, argv=(), *, prog=None, stdin="", env=None, stdout=None):
    """A console script's MAIN in this process: (exit code, stdout,
    stderr). With PROG, sys.argv is [PROG, *ARGV] and MAIN() reads it;
    without, MAIN(list(ARGV)). The exit code is what `sys.exit(MAIN())`
    gives a process: of the value MAIN returns, or of the SystemExit it
    raises (`exit_code`). STDIN and ENV as `inproc`; STDOUT a stream
    written to in place of a new one (a terminal's stand-in)."""
    out, err = (io.StringIO() if stdout is None else stdout), io.StringIO()
    argv = list(argv)
    given = mock.patch.object(sys, "argv", [prog, *argv]) if prog else contextlib.nullcontext()
    extra = mock.patch.dict(os.environ, env) if env else contextlib.nullcontext()
    with given, mock.patch.object(sys, "stdin", io.StringIO(stdin)), extra, \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = exit_code(main() if prog else main(argv), err)
        except SystemExit as e:
            code = exit_code(e.code, err)
    return code, out.getvalue(), err.getvalue()


def inproc(root, *argv, stdin="", env=None):
    """`tjs -C ROOT ARGV` in this process: (exit code, stdout, stderr).
    STDIN is what the command reads (empty: at its end at once, as the
    suite runner's /dev/null is, never a developer's terminal); ENV
    entries are set for the call."""
    from taxjson.cli import main as cli_main
    return tool_inproc(cli_main.main, ("-C", str(root), *argv), prog="tjs", stdin=stdin, env=env)


def inproc_let_go(root, *argv, **kw):
    """`inproc` of a command that takes the project's run lock (`tjs run`,
    `tjs close-year`): the lock, held for the life of a process (pipeline/run
    `_acquire_run_lock`), let go after it, as the process's end would, so a
    `tjs clean` after it never finds the project busy, whatever ran first in
    the process."""
    from taxjson.pipeline import run_state
    held, run_state.run_lock = run_state.run_lock, None
    try:
        return inproc(root, *argv, **kw)
    finally:
        if run_state.run_lock is not None:
            run_state.run_lock.close()
        run_state.run_lock = held
