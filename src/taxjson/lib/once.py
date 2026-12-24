"""What a command has already warned about, for the warnings `lib` says once.

A warning said once per process was lost when a command another one runs in this
process said it first and its stderr was dropped: the mark stayed, the words did
not. The sets live here so that `pipeline/run_state.py`, which `lib` can't import,
can scope all of them: a nested command (one another builds on, a call in this
process) starts knowing what its caller said, and what it says itself is forgotten
when it returns, kept with it (`nested`'s marks) until its caller shows it
(`adopt`). So a warning is said once in a chain of commands, until the next
`tjs run`. A tool whose stderr becomes a work/ file's .diag says its warnings as
it would in a process of its own (`own_process`), and each `tjs` command a
process runs (`cli/main.main`, which a command never calls: TJ-5931) starts
afresh.
"""
import contextlib
from typing import Any, Iterator, List, Set

_SETS: List[Set[Any]] = []


def said_set() -> Set[Any]:
    """A module's set of what it has said once."""
    said: Set[Any] = set()
    _SETS.append(said)
    return said


def forget_all() -> None:
    """A new run says its warnings again."""
    for said in _SETS:
        said.clear()


@contextlib.contextmanager
def nested() -> Iterator[List[Set[Any]]]:
    """A nested command's marks last until it returns. In place: each module
    holds its set by name. A set first made inside (its module was imported
    there) starts empty after. Yields the list its marks are put in when it
    returns (in `_SETS`'s order), for `adopt` if its caller shows what it
    said: kept with that command, never as the last one's (TJ-5950)."""
    saved = [set(said) for said in _SETS]
    marks: List[Set[Any]] = []
    try:
        yield marks
    finally:
        marks[:] = [set(said) for said in _SETS]
        for i, said in enumerate(_SETS):
            said.clear()
            if i < len(saved):
                said.update(saved[i])


@contextlib.contextmanager
def own_process() -> Iterator[None]:
    """A tool run as a process of its own (pipeline/dispatch `run_cmd`, its
    stderr captured for a work/ file's .diag): it starts knowing nothing, as the
    same tool run out of process does, so its .diag holds every line it says, and
    what it says is forgotten when it returns (the words went to the file, not to
    a person). In place, as `nested`."""
    saved = [set(said) for said in _SETS]
    for said in _SETS:
        said.clear()
    try:
        yield
    finally:
        for i, said in enumerate(_SETS):
            said.clear()
            if i < len(saved):
                said.update(saved[i])


def adopt(marks: List[Set[Any]]) -> None:
    """The caller showed a nested command's stderr: what it said (`marks`,
    its `nested`'s) is said."""
    for said, nested_said in zip(_SETS, marks):
        said.update(nested_said)
