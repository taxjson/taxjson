"""The `--json` contract: each output's `schema_version`, in one place.

Every `--json` output is one JSON object whose top-level `schema_version`
is the integer SCHEMAS gives it (docs/settings.md, "`--json` outputs").
An output is a command, or a mode of it that prints a document of its own
(`compare --save`, `years --diff`, `amt YEAR`), or a taxjson-* tool's
document no command prints. A variant of one (empty, not applicable,
nothing to compare, the other country's form) carries its output's number.

New keys may be added at any depth, and new enum values; the number goes up
(announced in docs/upgrading.md) when a key is removed, renamed or moved, a
value changes type, unit or meaning, or an enum value is renamed or removed.

`versioned(doc, output, said)` sets it: the doc with its number, refused
when it is not a dict or already carries another one. Its one caller is the
one writer of every document, lib/json_out `json_out`, which also holds the
documents' byte forms (backlog TJ-5696). tests/test_json_contract.py holds
every `--json` to an entry here, every output to a golden view (or a test,
UNHELD there) and every entry to its docs row.

`books_state` (BOOKS_STATE_KEY) is the one key the documents share beside
the number (the owner's ruling of 2026-12-05, backlog TJ-5722): a command
that checks the state of the books it reads and prints a document all the
same (cli/books_state: an entry that warns, or one that refuses and prints
over a problem its refusal does not cover, TJ-5801) says in each document
it prints what its warning said on stderr, `{"clean": bool, "problems":
[...]}`, each problem `{"kind", "text"}` with `"year"` where it has one
(lib/run_problems; cli/books_checks `books_state`, the one writer of the
value; backlog TJ-5853). What the command's check of its books found is
passed as an argument, never held here (backlog TJ-5696): `said_of` makes
it, `(command, value)` (Said), the command keeps it on its arguments
(cli/books_checks `note_books`, `relay_books`; read by `said_by`), and each writer is given it
(lib/json_out `json_out`'s `said`), which `versioned` adds to that
command's documents: the outputs whose command (`command_of`: an id's first
word, whole) is the one that made the check, so `fees`' check never reaches
a `fees-sum` document, and a mode's output (`compare --list`) is its
command's. A tool's document too, which the command runs in this process
(its `main(said=...)`) or out of it (`books_state_env`, `take_books_state`).
No document gets a state its own command did not check: none said, no key
(a mode that reads no books, a tool run on its own, another command's
document made on the way).
"""
import json
import os
from typing import Any, Dict, Mapping, MutableMapping, Optional, Tuple

# An output's id is its words: the command (or tool) first, then the flags
# or arguments that select the mode. `YEAR` stands for a 4-digit year, and
# `a/b` for either word.
SCHEMAS: Dict[str, int] = {
    # Set up
    "checklist": 3,
    "checklist --done/--undo/--reset": 1,
    # 3: a year's `totals.income` leaves out the T5 box 18 capital-gains
    # dividends its lock records, given beside it as
    # `totals.capital_gains_dividends` (null for a lock that records none:
    # its income the gross) (backlog TJ-5660).
    "years": 3,
    "years --diff": 1,
    "align": 1,
    "align --write": 1,
    "fetch": 1,
    "fetch --list": 1,
    "elections": 1,
    "elections --pending": 2,
    "ticker-map --suggest": 1,
    # 2: before any run (no book names a symbol) `changes_books` and
    # `added_in_books` are null, not an empty list, beside `books_built`
    # false (the owner's decision of 2026-12-09, backlog TJ-5851).
    "update-tobase-map": 2,
    # Build the books
    "find-missing-history": 1,
    "compare": 1,
    "compare --save": 1,
    "compare --delete": 1,
    "compare --list": 1,
    "snapshot": 1,
    "clean": 1,
    "crypto-sends": 1,
    # Summaries
    "amt": 1,
    "amt YEAR": 1,
    "div-estimate": 1,
    # 2: an account's `dividend` leaves out its T5 box 18 capital-gains
    # dividends when [[capital_gains_dividends]] names some (backlog TJ-5661);
    # `run_state_problems` is gone: the run state is `books_state.problems`,
    # and each a `run-state` issue of `readiness` (the owner's decision of
    # 2026-12-09, backlog TJ-5803; both since v4.0.2, one move).
    "estimate": 2,
    "fx-cash": 1,
    "fx-cash --ledger v2": 1,
    "instalments": 1,
    "option-yield": 1,
    "plot-tax": 1,
    "stats": 1,
    # 2: as estimate's (backlog TJ-5661, TJ-5853).
    "sum": 2,
    "win-rates": 1,
    # Positions
    "list": 1,
    "shares": 1,
    "technicals": 1,
    "stress": 1,
    # Row listings
    "cash": 1,
    "dil": 1,
    "divs": 1,
    "events": 1,
    "fees": 1,
    "gains": 1,
    "gains-base": 1,
    "leaps": 1,
    "roc": 1,
    "staking": 1,
    "trades": 1,
    "transfers": 1,
    # Totals by type
    "ccd-sum": 1,
    "dil-sum": 1,
    "divs-sum": 1,
    "fees-sum": 1,
    "leaps-sum": 1,
    "losers": 1,
    "roc-sum": 1,
    "staking-sum": 1,
    "trades-sum": 1,
    "winners": 1,
    # Before you trade
    "wash-radar": 1,
    "buy-check": 1,
    "sell-check": 1,
    "rebuy": 1,
    "harvest": 1,
    "tips": 2,
    "watch": 1,
    # Before you file
    "form-export": 1,
    "gains-cra": 1,
    "t1135": 2,
    "reconcile-slips": 1,
    "slip-audit": 1,
    "slip-audit --import-cra": 1,
    # 2: `carried_back_inferred` is gone from a Canadian row (a balance typed
    # in settles no carry-back: backlog TJ-4886).
    # 3: `missing_books` removed, a missing base book stops it (exit 2)
    # instead (backlog TJ-5617).
    "carryover": 3,
    "option-boundary": 1,
    "handoff": 1,
    # Explain and check
    "audit": 1,
    "wash-sales": 1,
    "tax-logic": 1,
    "edge-cases": 1,
    "check-dates": 1,
    "check-tt": 1,
    "sanity": 1,
    "journals": 1,
    "renames": 1,
    "spinoffs": 1,
    "splits": 1,
    # Maintainer
    "channels": 1,
    # Tools
    "versions": 2,
    "default": 1,
    "compare-versions": 1,
    # The tools' own documents (a tjs command prints none of them)
    "taxjson-sum-gains": 1,
    "taxjson-sum-income": 1,
    "taxjson-audit": 1,
}

# The taxjson-* tools whose --json document is a command's (the command
# runs the tool): the output id they print.
TOOL_OUTPUTS: Dict[str, str] = {
    "taxjson-carryover": "carryover",
    "taxjson-fees-sum": "fees-sum",
    "taxjson-form-export": "form-export",
    "taxjson-harvest": "harvest",
    "taxjson-missing-history": "find-missing-history",
    "taxjson-reconcile-slips": "reconcile-slips",
    "taxjson-t1135": "t1135",
    "taxjson-wash-radar": "wash-radar",
}

BOTH = ("canada", "usa")
# The countries a golden view (or a fixture project of
# tests/test_json_contract.py) holds an output's shape on: both, but for a
# command only Canada has, and a document whose keys no country's rules
# shape (one book holds it). The US `handoff` is held by tests/test_handoff.py:
# no US book has a second year.
COUNTRIES: Dict[str, Tuple[str, ...]] = {o: ("canada",) for o in (
    "amt", "amt YEAR", "instalments", "option-boundary", "slip-audit",
    "slip-audit --import-cra", "t1135",
    "checklist --done/--undo/--reset", "years", "years --diff", "align",
    "align --write", "elections --pending", "update-tobase-map", "compare",
    "compare --save", "compare --delete", "compare --list", "snapshot",
    "handoff", "gains-cra", "find-missing-history", "clean", "tax-logic")}


def countries(output: str) -> Tuple[str, ...]:
    """The countries a golden view holds `output` on (COUNTRIES)."""
    return COUNTRIES.get(output, BOTH)


# The key a command that warns of stale books adds to each document it
# prints (the module's docstring).
BOOKS_STATE_KEY = "books_state"
# How a command hands what it said to a tool it runs out of process
# (pipeline/dispatch `run_cmd`, TAXJSON_DISPATCH=subprocess): the child's
# environment, which bin/_entry empties of it before the tool starts
# (`take_books_state`), giving it to the tool's main. Bound to the process
# that set it, the tool's parent: one inherited from further up (exported in
# a shell, passed on by a process between) is dropped, never taken; `tjs`
# drops it at its start (cli/main `main`), and `run_cmd` passes it only when
# the command said something. Not for a person to set.
BOOKS_STATE_ENV = "TAXJSON_BOOKS_STATE"
# What a command's check of its books found, as it is passed (`said_of`):
# (the command, its key's value).
Said = Tuple[str, Dict[str, Any]]
# The attribute of a command's arguments (its argparse Namespace) that holds
# its Said, set where the check is made (cli/books_checks `note_books`,
# `relay_books`), read by `said_by`: the books' state is an argument of the
# command's, passed on to each writer of its documents (backlog TJ-5696).
SAID_ATTR = "books_said"


def with_said(args: Any, said: Optional[Said]) -> Any:
    """A tool's arguments `args` (its argparse Namespace) with what the
    command that runs it found of its books (`said`: the tool's
    `main(said=...)`, given by pipeline/dispatch `run_cmd` or bin/_entry), for
    the command's document the tool prints (`said_by`); returns `args`."""
    setattr(args, SAID_ATTR, said)
    return args


def said_by(args: Any) -> Optional[Said]:
    """What the command whose arguments are `args` found of its books, as
    each writer of its documents is given it (lib/json_out `json_out`'s
    `said`); None when it made no check, or its documents do not say it."""
    said = getattr(args, SAID_ATTR, None)
    return said if isinstance(said, tuple) else None


def command_of(output: str) -> str:
    """The command (or tool) an output's id names: its first word, whole
    (the ids' form, above SCHEMAS). `fees-sum` is `fees-sum`'s, never
    `fees`'s; `compare --list` is `compare`'s."""
    return output.split()[0]


def versioned(doc: Mapping[str, Any], output: str,
              said: Optional[Said] = None) -> Dict[str, Any]:
    """`doc` with its output's `schema_version` (SCHEMAS[output]), first
    among its keys, and, when the command that prints it said what it found
    of its books (`said`, `said_of`'s) and `output` is one of its own (its
    command, `command_of`, is that command), with `books_state`
    (BOOKS_STATE_KEY), last; a
    new dict. Refused (ValueError): an output SCHEMAS does not know, a doc
    that is not a dict, one whose `schema_version` is another number (or
    not an integer), or one that carries another `books_state` than the
    command said."""
    if output not in SCHEMAS:
        raise ValueError(f"--json output {output!r} has no entry in "
                         f"lib/json_contract.SCHEMAS")
    if not isinstance(doc, dict):
        raise ValueError(f"--json output {output!r}: a JSON object, not "
                         f"{type(doc).__name__}")
    n = SCHEMAS[output]
    if "schema_version" in doc:
        have = doc["schema_version"]
        if type(have) is not int or have != n:
            raise ValueError(f"--json output {output!r}: schema_version "
                             f"{have!r}, the registry's is {n}")
    out: Dict[str, Any] = {"schema_version": n}
    out.update(doc)
    if said is not None and command_of(output) == said[0]:
        if doc.get(BOOKS_STATE_KEY, said[1]) != said[1]:
            raise ValueError(f"--json output {output!r}: its {BOOKS_STATE_KEY!r} is not what "
                             f"the command's check of its books said")
        out[BOOKS_STATE_KEY] = {k: [dict(p) for p in v] if isinstance(v, list) else v
                                for k, v in said[1].items()}
    return out


def _is_books_state(value: Any) -> bool:
    """Whether `value` has the key's one shape (cli/books_checks
    `books_state` writes it): `clean`, a boolean, and `problems`, a list
    of problems (lib/run_problems `is_doc`: a known kind, its text, an int
    year where it has one), empty exactly when clean."""
    from taxjson.lib.run_problems import is_doc
    if not isinstance(value, Mapping) or set(value) != {"clean", "problems"}:
        return False
    clean, problems = value["clean"], value["problems"]
    return (isinstance(clean, bool) and isinstance(problems, list)
            and all(is_doc(p) for p in problems) and clean == (not problems))


def said_of(command: str, value: Mapping[str, Any]) -> Said:
    """What `command` found of its books (`value`, cli/books_checks
    `books_state`'s), as it is passed to the writer of each of its documents
    (`versioned`'s `said`): a copy. A value of another shape is refused
    (ValueError): the key has one."""
    if not _is_books_state(value):
        raise ValueError(f"{BOOKS_STATE_KEY!r} of {command!r}: not the key's shape "
                         f"(clean, problems): {value!r}")
    return (command, {"clean": value["clean"], "problems": [dict(p) for p in value["problems"]]})


def books_state_env(said: Optional[Said]) -> Dict[str, str]:
    """The environment entry that hands what a command said (`said`) to a
    tool it runs out of process, with this process's id (the tool's
    parent's: `take_books_state`); {} when it said none."""
    if said is None:
        return {}
    return {BOOKS_STATE_ENV: json.dumps([os.getpid(), *said])}


def take_books_state(environ: MutableMapping[str, str], parent: int) -> Optional[Said]:
    """A tool's process starts (bin/_entry, `parent` its parent's process
    id): what the command that runs it said of its books, taken out of
    `environ` so that no process this one starts reads it as its own, for
    the tool's main (its `said`). Taken only from the process that runs this
    one: a value another process set (inherited from a shell or passed on by
    a process between) is dropped, and so is text that is not
    `books_state_env`'s; None then, and the tool's document carries no key."""
    text = environ.pop(BOOKS_STATE_ENV, None)
    if not text:
        return None
    try:
        pid, command, value = json.loads(text)
    except (TypeError, ValueError):
        return None
    if (type(pid) is int and pid == parent and isinstance(command, str)
            and _is_books_state(value)):
        return said_of(command, value)
    return None
