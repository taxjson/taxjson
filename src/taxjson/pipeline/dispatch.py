"""In-process dispatch for taxjson sub-tools.

The orchestrator historically spawned every sub-tool as a plain
`python -m taxjson.bin.<module>`. That breaks the
moment the app is frozen (PyInstaller's sys.executable is the bundled
app, not Python) and pays interpreter start-up per stage. The tool
commands are built by `python_module_argv` (lib/dispatch.py: never with
the current directory on sys.path, backlog TJ-0632); `run_cmd`
recognizes that command shape and executes the tool IN-PROCESS instead:
import the module, shim sys.argv, redirect stdio, map SystemExit to a
return code — returning a subprocess.CompletedProcess so call sites
keep their shape. It is the pipeline's (step 8 of the architecture
plan): it imports a taxjson.bin tool by name, which lib may not.

Anything that isn't a taxjson tool command, needs a TTY
(interactive=True — the corp-action election prompts), or is forced by
TAXJSON_DISPATCH=subprocess, still runs as a real subprocess.

In-process caveats (accepted; the tools are argv-driven and
stateless-by-design): module-level caches persist across calls within
one orchestrator run (a feature — parsers and price caches stay warm;
the once-only warnings are lib/once and pipeline/run_state, which scope a
command another builds on, `run_state.nested_command`, and a stage whose
stderr is its .diag runs as a process of its own, `once.own_process`),
and `cwd=` is honored by chdir around the call (the orchestrator runs
tools sequentially).

`tjs` itself is no tool: a command another builds on is a function call
(cli/carry_ledger `_ledger_run`, cli/estimate `_estimate_run`, cli/plan
`_harvest_run`; TJ-5920), and cli/main `main` refuses a call inside a
command (TJ-5931).
"""

import contextlib
import functools
import importlib
import io
import os
import subprocess
import sys
from typing import IO, Any, Callable, List, NamedTuple, Optional, Tuple

from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_OK
from taxjson.lib.dispatch import python_module_argv
from taxjson.lib.json_contract import Said

_ENV_FLAG = "TAXJSON_DISPATCH"


def tool_module(cmd: List[str]) -> Optional[Tuple[str, List[str]]]:
    """(module_name, argv) when `cmd` runs a taxjson.bin.X module with
    this Python, else None: python_module_argv's form (`-P -m X`),
    which taxjson builds (backlog TJ-0632), and a plain
    `-m X`, which run_cmd also takes (never run as is: out of process
    it goes through python_module_argv)."""
    if not cmd or cmd[0] != sys.executable:
        return None
    rest = [str(a) for a in cmd[1:]]
    if rest[:2] == ["-P", "-m"]:
        rest = rest[2:]
    elif rest[:1] == ["-m"]:
        rest = rest[1:]
    else:
        return None
    if rest and rest[0].startswith("taxjson.bin."):
        return rest[0], rest[1:]
    return None


def _use_subprocess() -> bool:
    return os.environ.get(_ENV_FLAG, "").strip().lower() == "subprocess"


def run_cmd(cmd: List[str], *,
            capture_output: bool = False,
            stdout: Optional[IO] = None,
            cwd: Optional[str] = None,
            interactive: bool = False,
            said: Optional[Said] = None,
            ) -> subprocess.CompletedProcess:
    """Run a tool command, in-process when possible.

    - said: what the running command's check of its books found (lib/
      json_contract `said_of`), for the command's document the tool
      prints: given to the tool's main (`main(said=...)`), in this process
      or out of it (`books_state_env`, which bin/_entry takes back). A tool
      that prints no command's document is given none (backlog TJ-5696).

    - capture_output: stdout+stderr returned as text on the result.
    - stdout: a writable TEXT file object stdout streams into
      (stderr is captured and returned — the run_to_file diag shape).
    - neither: the tool streams LIVE to the current stdio (wrapper
      passthrough); result stdout/stderr are None.
    - interactive: inherit the TTY (elections); always a subprocess.
    """
    spec = tool_module(cmd)
    if spec is None or interactive or _use_subprocess():
        if spec is not None:
            # Out of process through the console-script trampoline: the
            # same one-line errors, umask and pipe handling as
            # `taxjson-<tool>` (re-audit A2-0161).
            # Never with the cwd on sys.path (python_module_argv).
            cmd = python_module_argv(
                "taxjson.bin._entry",
                [spec[0].rsplit(".", 1)[-1], *spec[1]])
        # Captured output is for a program (a work/ file, a .diag, a
        # caller that parses it): never wrapped (lib/out.unwrapped).
        env = (dict(os.environ, TAXJSON_WIDTH="0")
               if (capture_output or stdout is not None) and not interactive
               else None)
        # What the running command said of its books goes with a tool that
        # prints the command's document (`said`; in process the tool's main
        # is given it), and nothing else: a value this process inherited is
        # no child's.
        from taxjson.lib.json_contract import BOOKS_STATE_ENV, books_state_env
        handed = books_state_env(said) if spec is not None else {}
        base = os.environ if env is None else env
        if handed or BOOKS_STATE_ENV in base:
            env = {k: v for k, v in base.items() if k != BOOKS_STATE_ENV}
            env.update(handed)
        # A stream the child inherits (shown to the person) is copied
        # into the command's log, the child seeing a terminal where there
        # is one (lib/command_log; nothing changes with no log open).
        from taxjson.lib.command_log import child_streams
        if stdout is not None:
            with child_streams(stderr=interactive) as fds:
                return subprocess.run(
                    cmd, stdout=stdout,
                    stderr=fds.get("stderr", (None if interactive
                                              else subprocess.PIPE)),
                    stdin=(None if interactive else subprocess.DEVNULL),
                    cwd=cwd, text=not interactive, env=env)
        with child_streams(stdout=not capture_output,
                           stderr=not capture_output) as fds:
            return subprocess.run(cmd, capture_output=capture_output,
                                  text=True, cwd=cwd, env=env, **fds)

    out_buf = io.StringIO() if capture_output else None
    err_buf = io.StringIO() if (capture_output or stdout is not None) \
        else None
    out_target = stdout if stdout is not None else out_buf
    rc = _in_process(spec, out_target, err_buf, cwd=cwd, said=said,
                     own_process=stdout is not None)
    return subprocess.CompletedProcess(
        cmd, rc,
        stdout=(out_buf.getvalue() if out_buf is not None else None),
        stderr=(err_buf.getvalue() if err_buf is not None else None))


def run_here(cmd: List[str], *, cwd: Optional[str] = None,
             said: Optional[Said] = None) -> int:
    """A tool command run in this process whatever TAXJSON_DISPATCH says,
    streaming to the current stdio under run_cmd's guard: its exit code.
    For a command another runs for its document (`run_captured`), which
    is an object only here: out of process it would be text on the
    process's own stdout (cli/plan `_harvest_run`, TJ-5920)."""
    spec = tool_module(cmd)
    if spec is None:
        raise ValueError(f"run_here: {cmd!r} is no taxjson tool command")
    return _in_process(spec, None, None, cwd=cwd, said=said, own_process=False)


def _in_process(spec: Tuple[str, List[str]], out_target: Optional[IO],
                err_buf: Optional[io.StringIO], *, cwd: Optional[str],
                said: Optional[Said], own_process: bool) -> int:
    """run_cmd's run of the tool `spec` (tool_module's) in this process:
    its argv, its cwd, its main under the console script's guard, its
    streams as `_call_main` redirects them; its exit code."""
    module_name, argv = spec
    old_argv = sys.argv
    old_cwd = os.getcwd() if cwd else None
    try:
        if cwd:
            os.chdir(cwd)
        sys.argv = [module_name.rsplit(".", 1)[-1]] + argv
        module = importlib.import_module(module_name)

        def _guarded() -> Any:
            # The tool's main under the console script's guard: an
            # unreadable input it reports in one line (exit 2) when
            # run as `taxjson-<tool>` is the same line here, not a
            # traceback (re-audit A2-0161).
            from taxjson.bin._entry import console_prog
            from taxjson.lib.cli_diag import guard_main
            main = (module.main if said is None
                    else functools.partial(module.main, said=said))
            return guard_main(console_prog(module_name))(main)()
        return _call_main(_guarded, out_target, err_buf, own_process=own_process)
    finally:
        sys.argv = old_argv
        if old_cwd is not None:
            os.chdir(old_cwd)


class Captured(NamedTuple):
    """What `run_captured` gives back: the exit code, the captured stderr
    (its messages), the `--json` documents the command wrote, each as the
    object its text would parse to (lib/json_out `DocumentSink`, TJ-5921),
    and whatever else it printed on stdout. `said`: what a command its
    caller ran under pipeline/run_state `nested_command` said once (its
    `NestedMarks`, which the caller puts here), adopted when the caller
    shows its stderr (run_state `relayed`; TJ-5950); None for no such
    command."""
    returncode: int
    stderr: str
    documents: Tuple[Any, ...] = ()
    stdout: str = ""
    said: Any = None


def run_captured(main: Callable[[], Any]) -> Captured:
    """`main` run in this process as run_cmd runs a tool with
    capture_output: its stderr captured as text, never wrapped, its
    SystemExit the exit code (its text on the captured stderr), a crash
    exit 1 with the traceback there; its `--json` document handed over as
    an object, not printed (lib/json_out `DocumentSink`, TJ-5921). For a
    command's own function another command runs for its document, under
    the guard that command's dispatcher gives it (cli/carry_ledger
    `_ledger_run`: the ledger as `tjs carryover --json` makes it, TJ-5639;
    cli/estimate `_estimate_run`, TJ-5915; cli/plan `_harvest_run`,
    TJ-5920). A tool such a command runs is run in this process
    (`run_here`), where the document can be an object."""
    from taxjson.lib.json_out import DocumentSink
    out_buf, err_buf = DocumentSink(), io.StringIO()
    rc = _call_main(main, out_buf, err_buf, own_process=False)
    return Captured(rc, err_buf.getvalue(), tuple(out_buf.documents),
                    out_buf.getvalue())


def _call_main(main: Callable[[], Any], out_target: Optional[IO],
               err_buf: Optional[io.StringIO], *, own_process: bool) -> int:
    """run_cmd's and run_captured's call of a main in this process, its
    streams redirected (`out_target`, `err_buf`; None: the process's own):
    its exit code."""
    rc = EXIT_OK
    with contextlib.ExitStack() as stack:
        if own_process:
            # A stage (run_to_file): its stderr is the work/ file's
            # .diag, which the .sum DIAGNOSTICS fold in. It says its
            # once-only warnings as the same tool out of process does,
            # whatever an earlier stage or the caller said, and what it
            # says does not count as said for them (lib/once).
            from taxjson.lib import once
            stack.enter_context(once.own_process())
        if out_target is not None or err_buf is not None:
            # Captured for a program, not shown to a person: never
            # wrapped (lib/out.unwrapped) — the .diag and work/
            # files keep whole lines whatever the terminal.
            from taxjson.lib.out import unwrapped
            stack.enter_context(unwrapped())
        if out_target is not None:
            stack.enter_context(contextlib.redirect_stdout(out_target))
        if err_buf is not None:
            stack.enter_context(contextlib.redirect_stderr(err_buf))
        try:
            r = main()
            rc = int(r) if r is not None else EXIT_OK
        except SystemExit as e:
            if e.code is None:
                rc = EXIT_OK
            elif isinstance(e.code, int):
                rc = e.code
            else:                       # sys.exit("message")
                # The tool's own words, as Python prints them: relayed.
                (err_buf if err_buf is not None
                 else sys.stderr).write(str(e.code) + "\n")
                rc = EXIT_FAILURE
        except (KeyboardInterrupt, BrokenPipeError):
            # A closed reader is the caller's to handle (a quiet
            # exit), never a tool crash with a traceback (A2-1417).
            raise
        except Exception:              # noqa: BLE001 — subprocess
            # isolation semantics: a crashing tool is a non-zero
            # exit with its traceback on stderr, never a crash of
            # the orchestrator.
            import traceback
            traceback.print_exc(file=(err_buf if err_buf is not None
                                      else sys.stderr))
            rc = EXIT_FAILURE
    return rc
