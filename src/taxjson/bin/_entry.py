"""Console-script trampolines: `taxjson-<tool>` → `<module>.main()` with
an owner-only umask first.

Every taxjson tool reads or writes tax data (statements, books, reports,
form exports). `taxjson` itself sets the umask in its own main(); the
stand-alone `taxjson-*` entry points route through here so a direct
invocation gets the same guarantee without each module having to
remember it. pyproject.toml maps `taxjson-foo = "taxjson.bin._entry:mod"`
and `from taxjson.bin._entry import mod` resolves via the module-level
__getattr__ below (PEP 562) to a wrapper around taxjson.bin.mod:main.
"""
from __future__ import annotations

import importlib
import os
import re
import sys
from typing import Any, Callable

from taxjson.lib.cli_diag import guard_main, run_top_level
from taxjson.lib.exit_codes import EXIT_INPUT


# Console-script names spelled out (pyproject.toml's [project.scripts]):
# taxjson_fees and fill_crypto_prices differ from the taxjson-<x> rule, the
# other two give what it gives. Here, not in lib/cli_diag: lib names no
# bin module (step 8 of the architecture plan).
_PROG_ALIASES = {
    "taxjson_fees": "taxjson-fees-sum",
    "to_base_curr": "taxjson-to-base-curr",
    "fill_crypto_prices": "taxjson-fill-crypto",
    "xlsx_to_csv": "taxjson-xlsx-to-csv",
}


def console_prog(module: str) -> str:
    """The console-script name of a bin module (`taxjson.bin.taxjson_corp_
    actions` or `taxjson_corp_actions` -> `taxjson-corp-actions`)."""
    name = str(module).rsplit(".", 1)[-1]
    if name in _PROG_ALIASES:
        return _PROG_ALIASES[name]
    if name.startswith("taxjson_"):
        name = name[len("taxjson_"):]
    return "taxjson-" + name.replace("_", "-")


def private_umask() -> None:
    """Add 077 to the process umask (never loosens a stricter one):
    new files are 0600, new directories 0700."""
    os.umask(os.umask(0o077) | 0o077)


def _version_override(prog: str) -> None:
    """TAXJSON_VERSION=vX.Y.Z taxjson-<tool> ...: the tool of that
    installed side-by-side copy runs, as `tjs` does it (lib/versions
    .override): not installed, or a release without this tool, stops
    with exit 2, never this taxjson's tool in its place."""
    if not os.environ.get("TAXJSON_VERSION"):
        return
    from taxjson.lib import versions as vs
    from taxjson.lib.out import fail
    try:
        vs.override(None, sys.argv[1:], prog=prog)
    except vs.VersionsError as e:
        fail(e.text, prog=prog, details=e.details, code=EXIT_INPUT)


def __getattr__(name: str) -> Callable[..., Any]:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise AttributeError(name)

    def run(said: Any = None) -> Any:
        # `said`: what the command that runs this tool found of its books
        # (lib/json_contract `take_books_state`), for the command's document
        # the tool prints; None for a console script run on its own.
        private_umask()
        # Each file the tool writes into a project's work/ or reports/ is
        # noted as taxjson's, whatever the tool imports (lib/records
        # `note_written`, lib/safe_write `on_publish`: TJ-6186).
        from taxjson.lib.records import note_written
        from taxjson.lib.safe_write import on_publish
        on_publish(note_written)
        main = importlib.import_module(f"taxjson.bin.{name}").main
        if said is not None:
            import functools
            main = functools.partial(main, said=said)
        # An unreadable input path (missing, a directory, not UTF-8,
        # not JSON) is one `<prog>: error:` line with exit 2 for every
        # console script, never a traceback (audit S070-23 / S079-10);
        # a closed pipe is a quiet exit (A2-1426).
        prog = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] \
            else console_prog(name)
        _version_override(console_prog(name))
        # Ctrl-C and a closed stdout pipe: one line / a quiet exit, not
        # a traceback (re-audit A2-1425, A2-0785); run_top_level also
        # replaces unencodable characters (A2-1427).
        return run_top_level(prog, guard_main(prog)(main))

    run.__name__ = name
    return run


if __name__ == "__main__":
    # `python -m taxjson.bin._entry <module> ARGS...`: the subprocess form
    # pipeline/dispatch uses, so a tool run out of process gets the same
    # umask, one-line errors and pipe handling as its console script
    # (`python -m taxjson.bin.<module>` skipped all three — A2-0161).
    if len(sys.argv) < 2:
        # A usage error: the table's 2 (backlog TJ-5893: it was 1, a text exit).
        from taxjson.lib.out import put
        put("usage: python -m taxjson.bin._entry <module> [ARGS...]", sys.stderr)
        sys.exit(EXIT_INPUT)
    # What the command that runs this tool said of its books, for the
    # command's document when the tool prints it (lib/json_contract): taken
    # from the parent process only, one inherited from further up dropped,
    # and given to the tool's main.
    from taxjson.lib.json_contract import take_books_state
    _said = take_books_state(os.environ, os.getppid())
    _mod = sys.argv[1]
    sys.argv = [console_prog(_mod)] + sys.argv[2:]
    sys.exit(__getattr__(_mod)(_said))     # as the console script does
