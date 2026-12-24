"""Shared test helpers: the texts lib/symbol_codes' regexes read.

`regex_reads()` records, inside its block, each text a regular expression
of lib/symbol_codes is given, as (pattern, text): the module's compiled
patterns (its re.Pattern globals, and those its tuples and lists of them
hold), a pattern it compiles meanwhile, and its calls of the `re`
module's functions. A test of a long whitespace run holds the module to
its fix (review 018 L2, review 022 M4): the run is collapsed before any
regex reads it, but the collapse (`\\s+`) and the one-character class
of control characters (`_CONTROL_RE`), which are linear on any text, so
no pattern can backtrack over the run. What a time bound stood for,
read from the texts rather than timed (backlog TJ-5710). A regex of
another module the functions call is not seen.

Shared from: test_map_tokens_quotes_and_linked_writes,
test_questrade_description_key_linear_time
"""
import contextlib
import re
from unittest import mock

from taxjson.lib import symbol_codes

_READERS = ("match", "fullmatch", "search", "sub", "subn", "findall", "finditer", "split")
# The patterns that read a text before it is collapsed, linear on any
# text: the collapse itself and the control-character class.
LINEAR = (r"\s+", symbol_codes._CONTROL_RE.pattern)


def _text(name, args, kwargs, first):
    """The text a reader of `name` is given: its argument after `first`
    (a pattern's own sub takes the replacement first)."""
    at = first + (1 if name in ("sub", "subn") else 0)
    return args[at] if len(args) > at else kwargs["string"]


class _Pattern:
    """A compiled pattern that records each text it reads into `reads`."""

    def __init__(self, rx, reads):
        self._rx, self._reads = rx, reads

    def __getattr__(self, name):
        attr = getattr(self._rx, name)
        if name not in _READERS:
            return attr

        def read(*args, **kwargs):
            self._reads.append((self._rx.pattern, _text(name, args, kwargs, 0)))
            return attr(*args, **kwargs)
        return read


class _Re:
    """The `re` module as symbol_codes calls it, recording what it reads."""

    def __init__(self, reads):
        self._reads = reads

    def __getattr__(self, name):
        attr = getattr(re, name)
        if name == "compile":
            return lambda *a, **kw: _Pattern(re.compile(*a, **kw), self._reads)
        if name not in _READERS:
            return attr

        def read(pattern, *args, **kwargs):
            self._reads.append((getattr(pattern, "pattern", pattern), _text(name, args, kwargs, 0)))
            return attr(pattern, *args, **kwargs)
        return read


def _recorded(value, reads):
    """`value` with each compiled pattern in it recording (a pattern, or a
    tuple or list of patterns and of tuples holding them); None for a
    value that holds none."""
    if isinstance(value, re.Pattern):
        return _Pattern(value, reads)
    if isinstance(value, (tuple, list)):
        items = [_recorded(v, reads) for v in value]
        if any(i is not None for i in items):
            return type(value)(v if i is None else i for v, i in zip(value, items))
    return None


@contextlib.contextmanager
def regex_reads():
    """[(pattern, text)] that symbol_codes' regexes read inside the block."""
    reads = []
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(symbol_codes, "re", _Re(reads)))
        for name, value in list(vars(symbol_codes).items()):
            new = _recorded(value, reads)
            if new is not None:
                stack.enter_context(mock.patch.object(symbol_codes, name, new))
        yield reads


def whitespace_runs(reads):
    """The reads (pattern, text) of a pattern other than LINEAR's whose
    text holds two whitespace characters in a row."""
    return [(p, len(t)) for p, t in reads if p not in LINEAR and re.search(r"\s\s", t)]
