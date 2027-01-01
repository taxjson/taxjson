"""CLI diagnostics for taxjson bin tools.

Convention (docs/output-style.md, Messages): diagnostics go to stderr.
Shown to a person they start with their label — ``Warning: ...`` /
``Error: ...`` / ``Info: ...``; captured for a program (width 0: a
stage under ``tjs run``, a command the checklist reads) they keep
the GNU ``<prog>: warning: ...`` / ``<prog>: error: ...`` /
``<prog>: note: ...`` bytes, where ``<prog>`` is the installed
console-script name (e.g. ``taxjson-merge``). lib/out.message makes the
choice. Report content stays on stdout. Exit codes: 0 = success
(including "no data"), 1 = the tool's finding (mismatch/violation/lint
problem), 2 = usage/environment error.

These helpers cover only bin/ CLI diagnostics. Parser-layer warnings in
lib/brokerages/ keep their bare ``warning:`` shape — they feed the
.diag/DIAGNOSTICS machinery in pipeline/diagnostics.py, whose marker matcher
accepts both the bare and the prog-prefixed form.
"""

import contextlib
import re
import sys
from typing import (Any, Callable, Dict, Iterable, Iterator, Optional,
                    Tuple, Union)

from taxjson.lib.exit_codes import EXIT_BROKEN_PIPE as BROKEN_PIPE_EXIT
from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_INTERRUPTED


def warn(prog: str, msg: str, details=()) -> None:
    """`Warning: <msg>` (+ indented `details`), wrapped to the house
    width by lib/out; captured by a program (width 0), the unwrapped
    `<prog>: warning: <msg>`."""
    from taxjson.lib.out import emit
    emit("warning", msg, prog=prog, details=details, file=sys.stderr)


def error(prog: str, msg: str, details=()) -> None:
    from taxjson.lib.out import emit
    emit("error", msg, prog=prog, details=details, file=sys.stderr)


def note(prog: str, msg: str, details=()) -> None:
    from taxjson.lib.out import emit
    emit("note", msg, prog=prog, details=details, file=sys.stderr)



# ---------------------------------------------------------------------------
# Unreadable inputs and engine refusals: one line, exit 2 (audit S070-23 /
# S079-10 / S029-20). A missing path, a directory, a non-UTF-8 file or bad
# JSON used to surface as a traceback (exit 1) in a dozen tools while their
# siblings printed `no such file` and exited 2.

def _no_space_errnos() -> frozenset:
    import errno
    return frozenset(e for e in (errno.ENOSPC, errno.EFBIG,
                                 getattr(errno, "EDQUOT", None))
                     if e is not None)


# A write that failed for want of room: a full disk (ENOSPC), a quota
# (EDQUOT) or a file-size limit (EFBIG, `ulimit -f`).
NO_SPACE_ERRNOS = _no_space_errnos()
# Their fix, said after the headline (backlog TJ-0106).
NO_SPACE_FIX = "free some space on the disk and run again"


def is_no_space(exc: BaseException) -> bool:
    """True for an OSError a full disk, a quota or a file-size limit
    raised."""
    return isinstance(exc, OSError) and exc.errno in NO_SPACE_ERRNOS


def no_space_text(exc: OSError, what=None) -> str:
    """`cannot write <what>: No space left on device (disk full?)`; with
    no `what` (a write to stdout, which has no file name) the file the
    exception names, else "the output"."""
    if what is None and getattr(exc, "filename", None):
        what = _shown_here(exc.filename)
    what = what or "the output"
    return f"cannot write {what}: {exc.strerror or exc} (disk full?)"


def _shown_here(path) -> str:
    """`path` relative to the folder the command was run in when it is
    inside it, else as given."""
    from pathlib import Path
    from taxjson.lib.out import relpath
    return relpath(path, Path.cwd())


def cannot_write(shown, exc: OSError, path=None, *, alt: str = ""):
    """(headline, fix) for an output that could not be written:
    `cannot write <shown>: <reason>`, naming the file asked for — never
    the temporary or backup file beside it — and what to do: free some
    space, or make the folder (or the file) writable; `alt` is appended
    to the fix (", or choose another -o"). `path`: the file on disk
    (default `shown`). It was "[Errno 13] Permission denied:
    '<out>.x1y2.part'" (backlog TJ-0056)."""
    import errno
    import os
    from pathlib import Path
    from taxjson.lib.safe_write import (READ_ONLY, READ_ONLY_FIX,
                                        ReadOnlyFileError)
    head = f"cannot write {shown}: {exc.strerror or exc}"
    if is_no_space(exc):
        return f"{head} (disk full?)", f"Free some space on the disk{alt}."
    if exc.errno == errno.EROFS:
        return head, f"The disk it is on is mounted read-only{alt}."
    if exc.errno not in (errno.EACCES, errno.EPERM):
        return head, ""
    folder = Path(path if path is not None else shown).parent
    if (isinstance(exc, ReadOnlyFileError)
            or os.access(folder, os.W_OK | os.X_OK)):
        # The file itself (the folder can be written).
        return (f"cannot write {shown}: {READ_ONLY}",
                f"{READ_ONLY_FIX.format(shown=shown)}{alt}.")
    fs = str(Path(str(shown)).parent)
    if fs == ".":
        return head, f"This folder is not writable: `chmod u+w .`{alt}."
    return head, (f"The folder {fs.rstrip('/')}/ is not writable: "
                  f"`chmod u+w {fs}`{alt}.")


class InputReadError(OSError):
    """An input file that exists but cannot be read as text (not UTF-8).
    An OSError, not a ValueError: the tools' data-error handlers (exit 1)
    must not swallow it — it is an environment error, exit 2."""


def utf8_fix(path) -> str:
    """What to do about a text input that is not UTF-8: a file the
    person types (a .tt, ticker.map, taxjson.toml, a JSON they edit) is
    saved again as UTF-8; an export is downloaded again too — a
    hand-typed .tt was told to "re-export it" (backlog TJ-0123)."""
    from pathlib import Path
    typed = Path(str(path)).suffix.lower() in (".tt", ".map", ".toml",
                                               ".txt", ".json")
    return ("save it as UTF-8 in your editor" if typed
            else "re-export it, or save it as UTF-8 in your editor")


def not_utf8_headline(shown, exc: UnicodeDecodeError) -> str:
    """`<shown>: not UTF-8 text (byte 0xNN at offset N)`: the headline
    of the message (the fix: utf8_fix)."""
    return (f"{shown}: not UTF-8 text (byte 0x{exc.object[exc.start]:02x} "
            f"at offset {exc.start})")


def not_utf8(path, exc: UnicodeDecodeError) -> InputReadError:
    """The error for a text input that is not UTF-8, naming the file —
    the bare UnicodeDecodeError carries no file name, so a latin-1
    ticker.map or a cp1252 re-saved broker export printed a traceback
    (or a one-liner) that never said WHICH file (audits S024-03 /
    S053-06)."""
    return InputReadError(f"{not_utf8_headline(path, exc)} — "
                          f"{utf8_fix(path)}")


def read_text_utf8(path, encoding: str = "utf-8-sig") -> str:
    """A text input's contents; a non-UTF-8 file raises InputReadError
    naming it (see not_utf8)."""
    from pathlib import Path
    try:
        return Path(path).read_text(encoding=encoding)
    except UnicodeDecodeError as e:
        raise not_utf8(path, e) from None


class OutputWriteError(OSError):
    """An output path that cannot be written (a directory, no permission,
    a missing folder): 'cannot write <path>: ...', exit 2. The input
    wording ('cannot read <out>.part: is a directory') named the wrong
    file and the wrong direction (re-audit A2-0707)."""


def write_text_atomic(path, text: Union[str, bytes], encoding: str = "utf-8") -> None:
    """Write `text` (bytes as they are) to `path` through a temp file of this write's own
    in the same folder (`<path>.<random>.part`; the old contents stay
    until the new ones are complete). A failure raises OutputWriteError
    naming `path` and leaves no .part behind. The temp is created fresh
    and a symlink at either name is never written through
    (lib/safe_write)."""
    from pathlib import Path
    from taxjson.lib.safe_write import keep_yours, write_atomic
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        keep_yours(path)        # (a folder of yours in a run's work/: moved, TJ-6240)
    if path.is_dir() and not path.is_symlink():
        raise OutputWriteError(f"cannot write {path}: is a directory")
    try:
        write_atomic(path, text, encoding=encoding)
    except OSError as e:
        raise OutputWriteError(
            f"cannot write {path}: {e.strerror or e}") from None


def read_stdin_utf8() -> str:
    """Standard input as UTF-8 text (a BOM dropped), whatever the locale:
    sys.stdin decodes with the locale's codec, so a JSON document with
    'Société' piped under an ASCII locale was refused while the same file
    named on the command line was read (re-audit A2-1219). A stream with
    no byte buffer (a test's StringIO) is read as is."""
    buf = getattr(sys.stdin, "buffer", None)
    if buf is None:
        return sys.stdin.read()
    data = buf.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise not_utf8("<stdin>", e) from None


class InputContentError(ValueError):
    """A named input whose CONTENT a tool refuses (a ticker.map rename
    cycle, a work/ document of the wrong shape): ``str(err)`` is one line
    that names the file. A ValueError, so the orchestrator's data-error
    handlers keep catching it; every guard_main-wrapped tool reports it
    as ``<prog>: error: <line>`` with exit 2 — the stand-alone tools
    printed a traceback for the refusals `tjs run` reports in one line
    (re-audit A2-0770 / A2-0793)."""


# Exit status of a tool whose reader went away (`taxjson-x | head`): the
# shell's 128 + SIGPIPE, with no traceback (re-audit A2-1426 / A2-1417), the
# table's code for it (lib/exit_codes).
# (BROKEN_PIPE_EXIT, imported above from lib/exit_codes: EXIT_BROKEN_PIPE.)


def tolerant_stdout() -> None:
    """Report text that the terminal's encoding cannot show degrades to
    '?' instead of a UnicodeEncodeError traceback: with
    PYTHONIOENCODING=ascii (or latin-1) every report that printed an em
    dash died mid-table (re-audit A2-0786). Top level only — a tool run
    in-process prints into its caller's buffer."""
    for stream, errors in ((sys.stdout, "replace"),
                           (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(errors=errors)
        except (AttributeError, ValueError, OSError):
            pass


def _stdout_closed_exit() -> None:
    """The reader of our stdout went away (`tjs trades | head -1`):
    stop quietly with the shell's SIGPIPE status, 141, and no traceback
    (re-audit A2-0785). stdout is pointed at /dev/null first so the
    interpreter's own flush at exit cannot fail again (exit 120)."""
    import os
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass
    raise SystemExit(BROKEN_PIPE_EXIT)


def _flush_stdout(prog=None, *, failed: bool = False) -> None:
    """Flush stdout at the top of the process. Output a full disk
    refused is said in one line naming `prog` (none given: not said):
    the command's error, exit 2, when it ended well; `failed`, it ends
    with an exit of its own other than 0 (an error, a finding), which it
    keeps (backlog TJ-4831). Output its guard sent to /dev/null
    (_RoomGuard) is said too."""
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _stdout_closed_exit()
    except OSError as e:
        if is_no_space(e):
            # Pointed at /dev/null, so the interpreter's own flush at
            # exit cannot fail again ("Exception ignored ...", exit 120).
            _stdout_to_devnull()
            if prog is not None:
                error(prog, describe_input_error(e))
                if not failed:
                    raise SystemExit(EXIT_INPUT)
    except (ValueError, AttributeError):
        pass
    guard = _GUARDS.get("stdout")
    if prog is not None and guard is not None and guard.lost is not None:
        lost, guard.lost = guard.lost, None     # said once
        error(prog, describe_input_error(lost))
        if not failed:
            raise SystemExit(EXIT_INPUT)


def _stdout_to_devnull() -> None:
    """Point this process's stdout at /dev/null (top of the process
    only: run_top_level)."""
    _to_devnull(sys.stdout)


def _to_devnull(stream: Any) -> None:
    """Point `stream`'s file descriptor at /dev/null: the interpreter's
    flush at exit, and a tool this process starts, write there."""
    import os
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, stream.fileno())
        finally:
            os.close(devnull)
    except (OSError, ValueError, AttributeError):
        pass


class _RoomGuard:
    """sys.stdout or sys.stderr at the top of the process (run_top_level)
    when a full device refuses its writes (`>/dev/full`, `2>/dev/full`, a
    full disk or quota: is_no_space): the refused bytes and all that
    follow go to /dev/null, and the first refusal is kept (`lost`)
    instead of raised in the middle of the command. stdout's loss is
    said once the command has run (_flush_stdout: one line; exit 2 for
    one that ended well, another exit kept); stderr's is said nowhere,
    as there is nowhere to say it, and the command keeps its own exit. Never a traceback, nor the interpreter's
    exit 120 at its own flush (backlog TJ-4831). Any other error is
    raised as before (a closed reader: BrokenPipeError)."""

    def __init__(self, inner: Any) -> None:
        self._tj_inner = inner          # lib/out.real_stream reads it
        self.lost: Optional[OSError] = None

    def _refused(self, exc: OSError) -> None:
        if self.lost is None:
            self.lost = exc
        _to_devnull(self._tj_inner)
        try:
            self._tj_inner.flush()      # the refused bytes, to /dev/null
        except (OSError, ValueError):
            pass

    def write(self, s: str) -> Any:
        try:
            return self._tj_inner.write(s)      # (what the stream returns)
        except OSError as e:
            if not is_no_space(e):
                raise
            self._refused(e)
            return len(s)

    def writelines(self, lines: Iterable[str]) -> None:
        try:
            self._tj_inner.writelines(lines)
        except OSError as e:
            if not is_no_space(e):
                raise
            self._refused(e)

    def flush(self) -> None:
        try:
            self._tj_inner.flush()
        except OSError as e:
            if not is_no_space(e):
                raise
            self._refused(e)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tj_inner, name)


# The guards of the process's standard streams while run_top_level runs
# a command: {"stdout": _RoomGuard, "stderr": _RoomGuard}.
_GUARDS: Dict[str, _RoomGuard] = {}


def stream_refused(name: str, exc: OSError) -> bool:
    """A full device refused what a child wrote to this process's `name`
    ("stdout" or "stderr") through it (lib/command_log copies a logged
    command's child there): kept as the guard's own refusal, said as its
    own would be (_flush_stdout). False where no guard is, or for an
    error other than no space."""
    guard = _GUARDS.get(name)
    if guard is None or not is_no_space(exc):
        return False
    guard._refused(exc)
    return True


@contextlib.contextmanager
def _guarded_streams() -> Iterator[None]:
    """Within it, sys.stdout and sys.stderr are _RoomGuard proxies (once:
    a command run inside another keeps the outer's), each flushed through
    its guard at the end. The process's own standard streams stay guarded
    after it: what the interpreter writes once the command is over (the
    text of a `SystemExit("...")`, as lib/out.fail raises; an atexit
    handler's note, lib/markets.flush_notes) and its own flush at exit go
    through the guard too, never exit 120 (backlog TJ-4831). Any other
    stream found at entry (a test's buffer) is put back."""
    saved, outer = (sys.stdout, sys.stderr), dict(_GUARDS)
    owned = []
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None or name in _GUARDS:
            continue
        if isinstance(stream, _RoomGuard):
            stream.lost = None          # an earlier command's, left here
        else:
            stream = _RoomGuard(stream)
            setattr(sys, name, stream)
        _GUARDS[name] = stream
        owned.append(name)
    try:
        yield
    finally:
        for name, was in zip(("stdout", "stderr"), saved):
            if name not in owned:
                continue
            guard = _GUARDS[name]
            try:
                guard.flush()
            except (OSError, ValueError):
                pass
            # (the stream it guards read through a command log's tee:
            # lib/out.real_stream, lib/command_log)
            from taxjson.lib.out import real_stream
            if not (getattr(sys, name) is guard
                    and real_stream(guard) is getattr(sys, f"__{name}__")):
                setattr(sys, name, was)
        _GUARDS.clear()
        _GUARDS.update(outer)


def _closed_streams_to_devnull() -> None:
    """A standard stream the process started without (`>&-`, `2>&-`:
    Python sets sys.stdout or sys.stderr to None) is /dev/null, as with
    `>/dev/null`: its descriptor is pointed there (a tool this process
    starts inherits /dev/null, not a closed descriptor that the next
    file opened would take) and the stream (and sys.__stdout__ /
    __stderr__) is a text stream on it, so `sys.stdout.write`,
    `json.dump(..., sys.stdout)` or `isatty()` writes or answers nothing
    instead of raising AttributeError (backlog TJ-4831). The top of the
    process only (run_top_level)."""
    import os
    for fd, name in ((1, "stdout"), (2, "stderr")):
        if getattr(sys, name) is not None:
            continue
        try:
            os.fstat(fd)
            free = False
        except OSError:
            free = True                 # closed: the descriptor is ours
        try:
            nul = os.open(os.devnull, os.O_WRONLY)
            if free and nul != fd:
                os.dup2(nul, fd)
                os.close(nul)
                nul = fd
            # (stderr line-buffered, as Python opens it)
            stream = open(nul, "w", buffering=1 if fd == 2 else -1,
                          encoding="utf-8", closefd=nul != fd)
        except OSError:
            continue
        setattr(sys, name, stream)
        if getattr(sys, f"__{name}__") is None:
            setattr(sys, f"__{name}__", stream)


def _argparse_error(self, message: str) -> None:
    """argparse's usage error in the house style: the usage line, then
    the message as lib/out lays out an error — `Error: <message>` shown
    to a person, argparse's own `<prog>: error: <message>` bytes when
    captured (width 0) — exit 2."""
    from taxjson.lib.out import message as _message
    self.print_usage(sys.stderr)
    self.exit(2, "\n".join(_message("error", message, prog=self.prog,
                                    stream=sys.stderr)) + "\n")


def labelled_usage_errors() -> None:
    """Make every argparse parser of this process report a usage error
    with the house label (_argparse_error). Called at the top of the
    process only (run_top_level)."""
    import argparse
    argparse.ArgumentParser.error = _argparse_error


def run_top_level(prog, fn, *a, interrupt_note="", **kw):
    """Run a command's main at the top of the process (the `taxjson`
    entry point and every `taxjson-*` console script): Ctrl-C is one
    `<prog>: interrupted` line with exit 130 (re-audit A2-0782 /
    A2-1425: a 25-50 line KeyboardInterrupt traceback), and a closed
    stdout pipe exits 141 quietly (A2-0785), and a usage error carries
    the house label (labelled_usage_errors). A standard stream closed at
    the start is /dev/null, and one a full device refuses is guarded
    (_closed_streams_to_devnull, _RoomGuard: backlog TJ-4831). Never
    around a command another runs (cli/main `main` refuses one inside a
    command, TJ-5931; a tool run in this process is under guard_main
    alone, so its Ctrl-C goes on to the caller, backlog TJ-1413)."""
    _closed_streams_to_devnull()
    tolerant_stdout()
    labelled_usage_errors()
    from taxjson.lib import out as _out
    with _guarded_streams():
        return _run_guarded(prog, fn, a, kw, interrupt_note, _out)


def _run_guarded(prog: Any, fn: Callable[..., Any], a: Tuple[Any, ...],
                 kw: Dict[str, Any], interrupt_note: Any, _out: Any) -> Any:
    """run_top_level's command, its streams set up."""
    try:
        # A message of more than one line shown to a person owes one
        # blank line before whatever is printed next, a raw print()
        # included (lib/out.show, docs/output-style.md).
        with _out.settling_streams():
            r = fn(*a, **kw)
        _flush_stdout(prog() if callable(prog) else prog,
                      failed=r not in (None, 0))
        return r
    except SystemExit as e:
        if e.code is not None and not isinstance(e.code, int):
            # The interpreter prints the exit text to stderr: after the
            # blank line a message there owes.
            _out.settle(sys.stderr)
        # Output a full device refused: said, as when it returns (exit
        # 2 for one that ended well; another exit is kept).
        _flush_stdout(prog() if callable(prog) else prog,
                      failed=e.code not in (None, 0))
        raise
    except BrokenPipeError:
        _stdout_closed_exit()
    except KeyboardInterrupt:
        try:
            sys.stdout.flush()
        except Exception:                                # noqa: BLE001
            pass
        print("", file=sys.stderr)          # end the ^C line
        # (both may be callables: `taxjson` knows its command only once
        # argv is parsed)
        prog = prog() if callable(prog) else prog
        note_ = interrupt_note() if callable(interrupt_note) \
            else interrupt_note
        error(prog, "interrupted" + (f" — {note_}" if note_ else ""))
        raise SystemExit(EXIT_INTERRUPTED)


def describe_input_error(exc: BaseException) -> str:
    """The one-line text for an input a tool could not read."""
    import json
    fn = getattr(exc, "filename", None)
    if isinstance(exc, (InputReadError, OutputWriteError)):
        return str(exc)
    if is_no_space(exc):
        # A full disk: a write failed — often to stdout, which a stage's
        # caller redirects to a work/ file, and an OSError for that names
        # no file. It was the bare "[Errno 27] File too large" (backlog
        # TJ-0106); `tjs run` names the work/ file.
        return f"{no_space_text(exc)} — {NO_SPACE_FIX}"
    if isinstance(exc, FileNotFoundError):
        return f"no such file: {fn}"
    if isinstance(exc, IsADirectoryError):
        return f"cannot read {fn}: is a directory"
    if isinstance(exc, NotADirectoryError):
        return f"no such file: {fn}"
    from taxjson.lib.safe_write import ReadOnlyFileError
    if isinstance(exc, ReadOnlyFileError):
        # A user file made read-only, refused (lib/safe_write; TJ-0107).
        h, fix = cannot_write(_shown_here(fn), exc)
        return f"{h} — {fix[:-1]}"
    if isinstance(exc, PermissionError):
        return _permission_text(exc, fn)
    if isinstance(exc, UnicodeDecodeError):
        return (f"cannot read input: not UTF-8 text (byte "
                f"0x{exc.object[exc.start]:02x} at offset {exc.start})")
    if isinstance(exc, json.JSONDecodeError):
        return f"cannot read input: not valid JSON ({exc})"
    if isinstance(exc, OSError) and fn:
        # ELOOP (a symlink loop), EIO, ENAMETOOLONG...: the file and the
        # reason, not a traceback (re-audit A2-0791).
        return f"cannot read {fn}: {exc.strerror or exc}"
    if isinstance(exc, RuntimeError):
        # pathlib's resolve() on a symlink loop (Python < 3.13).
        return f"cannot read input: {exc}"
    return str(exc)


# A temporary file safe_write writes beside the one asked for
# (<name>.<8 random>[.<tag>].part): a message names the file asked for.
_TEMP_PART_RE = re.compile(r"\.[A-Za-z0-9_]{8}(?:\.[A-Za-z0-9_]+)?\.part$")


def _permission_text(exc: OSError, fn) -> str:
    """A PermissionError a writer did not word itself: the file named
    from where the command was run (never the temporary file beside
    it), and the fix when it is clear — `chmod u+r` a file this user may
    not read, `chmod u+w` a folder this user may not write. It was
    "permission denied: /abs/path" (backlog TJ-0218)."""
    import os
    if not fn:
        return f"permission denied: {exc.strerror or exc}"
    fn = str(fn)
    final = _TEMP_PART_RE.sub("", fn)
    shown = _shown_here(final)
    reason = exc.strerror or "Permission denied"
    try:
        if os.path.isfile(fn) and not os.access(fn, os.R_OK):
            return (f"cannot read {shown}: {reason} — `chmod u+r {shown}` "
                    f"lets taxjson read it")
        folder = os.path.dirname(os.path.abspath(fn))
        if (os.path.isdir(folder) and os.access(folder, os.X_OK)
                and not os.access(folder, os.W_OK)):
            h, fix = cannot_write(shown, exc, final)
            return f"{h} — {fix[:-1]}" if fix else h
    except (OSError, ValueError):
        pass
    return f"permission denied: {shown}"


_INPUT_ERRORS = (InputReadError, OutputWriteError, FileNotFoundError, IsADirectoryError, NotADirectoryError,
                 PermissionError, UnicodeDecodeError)


def _is_symlink_loop(exc: BaseException) -> bool:
    return isinstance(exc, RuntimeError) and "symlink loop" in str(exc).lower()


def input_error_text(exc: BaseException) -> Optional[str]:
    """The one line guard_main reports with exit 2 for `exc`, an input
    or output that cannot be read or written (an OSError but a closed
    pipe, a symlink loop, not UTF-8, not JSON, an InputContentError);
    None for anything else. For a command that must add to it before it
    stops (close-year: nothing was written, backlog TJ-4627)."""
    import json
    if isinstance(exc, BrokenPipeError):
        return None
    if (isinstance(exc, _INPUT_ERRORS + (json.JSONDecodeError, OSError))
            or _is_symlink_loop(exc)):
        return describe_input_error(exc)
    if isinstance(exc, InputContentError):
        return str(exc)
    return None


def _guard_flush() -> None:
    # A BrokenPipeError propagates to guard_main's handler.
    try:
        sys.stdout.flush()
    except (AttributeError, ValueError):
        pass


def guard_main(prog: str, *, value_errors: bool = False):
    """Decorator for a bin tool's main(): an unreadable input (any
    OSError, a symlink loop, not UTF-8, not JSON), an InputContentError
    (and, with `value_errors`, any engine/loader ValueError — the
    refusals taxjson-gains already reports this way) becomes
    ``<prog>: error: <one line>`` with exit 2 instead of a traceback.
    An engine stopped at a money site (model/money `MoneySiteError`, a
    bug) is the one line naming the site, with exit 1. A reader that goes
    away (`| head`) is a quiet exit 141."""
    import functools
    import json
    # A command's symbol argument that names no contract (`//QZM26.US`):
    # a refusal of the argument, not a traceback (backlog TJ-5150).
    from taxjson.lib.futures_prefixes import FuturesSymbolError

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            try:
                try:
                    r = fn(*a, **kw)
                except SystemExit as e:
                    try:
                        _guard_flush()
                    except BrokenPipeError:
                        raise
                    except OSError:
                        # Already failing (an inner guard said why: the
                        # tools' main is guarded, and so is the entry
                        # that runs it): the output that cannot be
                        # flushed — a full disk — is not said again
                        # (backlog TJ-0106).
                        if e.code in (None, 0):
                            raise
                    raise
                _guard_flush()      # a broken pipe surfaces here, not
                return r            # at interpreter exit (exit 120)
            except BrokenPipeError:
                _stdout_closed_exit()       # quiet, exit 141
            except _INPUT_ERRORS + (json.JSONDecodeError, OSError) as e:
                error(prog, describe_input_error(e))
                raise SystemExit(EXIT_INPUT)
            except (InputContentError, FuturesSymbolError) as e:
                error(prog, str(e))
                raise SystemExit(EXIT_INPUT)
            except TypeError as e:
                from taxjson.model import money as M
                if not isinstance(e, M.MoneySiteError):
                    raise
                # Exact money's stop: the site, to report, not a
                # traceback (TJ-3104).
                error(prog, M.stopped_text(e.site, e.cause))
                raise SystemExit(EXIT_FAILURE)
            except ValueError as e:
                if not value_errors:
                    raise
                error(prog, str(e))
                raise SystemExit(EXIT_INPUT)
            except RuntimeError as e:
                if not _is_symlink_loop(e):
                    raise
                error(prog, describe_input_error(e))
                raise SystemExit(EXIT_INPUT)
        return wrapper
    return deco


def tax_year(value: str) -> int:
    """argparse type for --year: an integer in 1900..next year, the range
    `tjs init` and [settings] year enforce (audit S033-16: 0 meant
    'all history' and a 2-digit year silently matched nothing)."""
    import argparse
    from datetime import date
    try:
        y = int(str(value).strip())
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a year")
    hi = date.today().year + 1
    if not 1900 <= y <= hi:
        raise argparse.ArgumentTypeError(
            f"{y} is not a plausible tax year (expected 1900..{hi})")
    return y
