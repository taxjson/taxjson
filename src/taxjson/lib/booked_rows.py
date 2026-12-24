"""Rows booked by hand (backlog TJ-5652). A parser's UNBOOKED line names
its row by a key (lib/brokerages/base `row_key`: FILE:LINE:HASH, the
file's name as diagnostics show it, the export line, a hash of the row's
content), right after its prefix (`[row=...]`). A .tt row line that books
the row by hand carries the key (`row=<key>`, lib/tt_format
`take_row_key`). The run (pipeline/stages) reads the account's keys
(`read_bookings`: two lines that book one row are refused; a line that
books a commission refund's row with another action, amount, sign or
currency too, `misbooked_refunds`), takes each
booked row out of its parse's UNBOOKED lines (`booked_text`: the parse's
.diag lists it once, as `note: booked by hand (row=...)`, which the .sum
DIAGNOSTICS keep), and refuses a key that names no UNBOOKED row of the
run (`matched_in`, `unmatched`): the export's row changed, is gone, or
the parser books it now.

A key matches on its file and its hash, never its line: a row that moves
to another line of the export still matches, a changed row does not. A
row of another export with the same cells (so the same hash) is the same
event only where the parse's dedup reads the two exports as copies of one
broker account's statement (bin/taxjson_sort `export_pairs`, COPY): then
the one line books both, and the run says so. Any other such row (a second
broker account's, a statement of another year) is a row of its own, left
UNBOOKED until its own line books it (backlog TJ-6004). Where the two are
one broker account's exports not read as copies (THIN: they overlap too
thinly to tell; APART: their periods do not meet), the row's UNBOOKED line
is followed by one that names the booked row and both ways out
(`twin_text`), and two lines that book such a pair are an ATTENTION line
on every run (`twice_text`), unless their periods do not meet."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.brokerages.base import (ROW_TOKEN_PATTERN, parse_strict_number,
                                         row_key_parts, row_token,
                                         row_token_text, shown_name,
                                         unbooked_advice_file,
                                         unbooked_line_key)
from taxjson.lib.tt_format import strip_tt_comment, take_row_key, tt_lines

# How a booked row's UNBOOKED line is kept in the parse's .diag.
BOOKED_PREFIX = "note: booked by hand"
# A booked row's note: `note: booked by hand (row=<key> at <.tt line>...`
# (the key as `row_token` writes it, read by base's grammar of it,
# ROW_TOKEN_PATTERN; an UNBOOKED line's own key is read by base
# `unbooked_line_key`).
_NOTE_KEY = re.compile(r'\(' + ROW_TOKEN_PATTERN + ' at ')
# A copy's note: `(<its row=> at <.tt line>, the same row as <row=>): `.
_NOTE_COPY = re.compile(r'\((?P<copy>row=(?:"(?:[^"\\]|\\.)*"|\S+?)) at (?P<where>.+?), '
                        r'the same row as (?P<first>row=(?:"(?:[^"\\]|\\.)*"|\S+?))\): ')


@dataclass(frozen=True)
class Booking:
    """One .tt line's `row=` key: the key as the line writes it, its file
    as diagnostics show it (masked: `shown_name`), its line and hash,
    where the line is (inputs/<account>/<file.tt>:N, masked), and the line
    as written (`text`)."""
    key: str
    file: str
    line: int
    hash: str
    where: str
    text: str = ""

    @property
    def shown(self) -> str:
        """The key as the run's files may hold it (its file masked)."""
        return f"{self.file}:{self.line}:{self.hash}"


class BookedRowError(ValueError):
    """Two .tt lines that book one UNBOOKED row (headline, details)."""

    def __init__(self, head: str, *details: str) -> None:
        super().__init__(head)
        self.details = details


def read_bookings(tt_files: Sequence[Path], account: str) -> List[Booking]:
    """The `row=` keys of the account's .tt files, in file and line order.
    A line whose key is malformed, a CASHMOVE line (its `row=` names a
    cash move: lib/cash_lines) and an unreadable file are left to the .tt
    stage, which refuses or reads them. Two lines whose keys name one row
    (its file and hash) raise BookedRowError; two that book a row and its
    copy in another export are refused by `booked_text`."""
    from taxjson.lib.cli_diag import read_text_utf8
    out: List[Booking] = []
    by_row: Dict[Tuple[str, str], Booking] = {}
    for tt in tt_files:
        try:
            text = read_text_utf8(tt)
        except (OSError, UnicodeError, ValueError):
            continue
        for n, line in enumerate(tt_lines(text), 1):
            if line.split(None, 1)[:1] == ["CASHMOVE"]:
                continue
            try:
                key = take_row_key(line)[1]
            except ValueError:
                continue
            parts = row_key_parts(key) if key is not None else None
            if parts is None:
                continue
            b = Booking(key, shown_name(parts[0]), parts[1], parts[2],
                        f"inputs/{account}/{shown_name(tt)}:{n}", line)
            first = by_row.get((b.file, b.hash))
            if first is not None:
                raise _booked_twice(first, b)
            by_row[(b.file, b.hash)] = b
            out.append(b)
    return out


def _booked_twice(first: Booking, b: Booking) -> BookedRowError:
    """Two .tt lines that book one row (or a row and its copy)."""
    return BookedRowError(
        f"{first.where} and {b.where} book the same UNBOOKED row "
        f"({row_token(first.key)}"
        + (f", {row_token(b.key)}" if b.key != first.key else "") + ")",
        "A row is booked once (the same row in two overlapping exports of "
        "one account too: the one line books both): keep one of the lines.")


# How bin/taxjson_sort `export_pairs` reads two exports (its COPY, THIN
# and APART: kept here as strings, so this module imports no stage).
PAIR_COPY, PAIR_THIN, PAIR_APART = "copy", "thin", "apart"
Pairs = Callable[[str, str], Tuple[str, str]]


def twin_text(row: str, booked: Booking, why: str) -> str:
    """The line under an UNBOOKED row `row` (its file, as keys name it) whose
    cells a .tt line books in another export of one broker account, the two
    not read as copies (`why`): its continuation in the .diag, shown with it."""
    other = row_key_parts(booked.key)
    first = other[0] if other else booked.file
    return (f"  the same cells as {row_token(booked.shown)}, booked at "
            f"{booked.where}; {first} and {row} are not read as copies "
            f"({why}). The same row downloaded twice: remove the older export "
            f"or its overlap, and do not book it again. Another event: book it "
            f"with its own line.")


def twice_text(a: Booking, b: Booking, why: str) -> str:
    """The ATTENTION line of two .tt lines that book rows of the same cells
    in two exports of one broker account not read as copies (`why`)."""
    return (f"warning: ATTENTION: {a.where} and {b.where} book "
            f"{row_token(a.shown)} and {row_token(b.shown)}, the same cells in "
            f"two exports of one broker account not read as copies ({why}): "
            f"booked twice. If it is one row downloaded twice, remove one of "
            f"the lines and the older export or its overlap; if two events, "
            f"keep both.")


def _line_key(line: str) -> Optional[Tuple[Tuple[str, int, str], int]]:
    """((file, line, hash), where the message starts) of the key an
    UNBOOKED line names (base `unbooked_line_key`), or None."""
    k = unbooked_line_key(line)
    parts = row_key_parts(k[0]) if k is not None else None
    return (parts, k[1]) if parts is not None else None


def misbooked_refunds(bookings: Iterable[Booking],
                      refunds: Dict[Tuple[str, str], Tuple[float, str]]) -> List[str]:
    """What is said of each line among `bookings` that books a commission
    refund the parse left UNBOOKED and is not that refund (backlog
    TJ-5689). `refunds`: {(the file, the hash) of an UNBOOKED refund's row
    key, what a booking matches by: (its cash, its currency)}, the parse's
    cash events marked `refund` (lib/cash_events `unbooked_refunds`). The
    line that books a refund lowers the cost of the trade it refunds: an
    ADJUST of minus the refund, in the refund's currency. One of another
    sign, amount or currency moved the cost the wrong way, and a line of
    another action (a FEE, an INTEREST line) made the refund an expense or
    income, and nothing said so. A rebate that refunds several trades is
    one keyed line of the whole amount and lines without a key that split
    it (the run says how: pipeline/stages `_mark_booked_rows`). A line the
    .tt stage refuses (no action, an ADJUST with no amount or a number it
    cannot read) is left to it."""
    out: List[str] = []
    for b in bookings:
        hit = refunds.get((b.file, b.hash))
        parts = strip_tt_comment(take_row_key(b.text)[0]).split()
        if hit is None or not parts:
            continue
        cash, cur = hit
        head = (f"{b.where}: `{b.text.strip()}` books the commission refund of "
                f"{cash:,.2f} {cur} ({row_token(b.key)})")
        want = (f"the line that books it is an ADJUST of {-cash:.2f} {cur}, minus the "
                f"row's cash in its currency (a refund lowers the cost of the trade it "
                f"refunds; one taken back raises it)")
        if parts[0].upper() != "ADJUST":
            out.append(f"{head} as {'an' if parts[0][:1].upper() in 'AEIOU' else 'a'} "
                       f"{parts[0]} line: {want}")
            continue
        try:
            amount = parse_strict_number(parts[5], field="number") if len(parts) > 5 else None
        except ValueError:
            continue
        if amount is not None and (parts[4].upper() != cur.upper()
                                   or abs(amount + cash) > 0.005):
            out.append(f"{head} as an adjustment of {parts[5]} {parts[4]}: {want}")
    return out


def booked_text(text: str, bookings: Iterable[Booking],
                pairs: Optional[Pairs] = None) -> Optional[str]:
    """A stage's captured .diag `text` (a parse's, the corporate-action
    stage's, the crypto sends') with each UNBOOKED line a booking names
    made its `note: booked by hand (row=<key> at <.tt line>)` line, the
    message kept after it. `pairs` (two exports' names as the keys show
    them -> (PAIR_COPY | PAIR_THIN | PAIR_APART | "", why): bin/taxjson_sort
    `export_pairs`, the parse's dedup) reads another export's row with the
    booked row's hash: a copy is booked too, its note saying whose copy it
    is; a row of one broker account's export not read as a copy stays
    UNBOOKED, `twin_text` under it; any other stays UNBOOKED (backlog
    TJ-6004). Two lines that book a row and its copy raise BookedRowError;
    two that book a THIN pair are an ATTENTION line (`twice_text`), after
    the later note. A file's advice line (base `unbooked_advice_text`) goes
    once no UNBOOKED row of the file is left. None when no line changes. A
    booking books only when its own row is among the text's UNBOOKED
    lines."""
    lines = text.splitlines()
    keys = [_line_key(ln) for ln in lines]
    here = {(k[0][0], k[0][2]) for k in keys if k is not None}
    own = {(b.file, b.hash): b for b in bookings if (b.file, b.hash) in here}
    if not own:
        return None

    def pair(a: str, b: str) -> Tuple[str, str]:
        return pairs(a, b) if pairs is not None else ("", "")
    twice: List[Tuple[Booking, Booking, str]] = []
    mine = list(own.values())
    for j, a in enumerate(mine):
        for b in mine[j + 1:]:
            if a.hash != b.hash:
                continue
            kind, why = pair(a.file, b.file)
            if kind == PAIR_COPY:
                raise _booked_twice(a, b)
            if kind == PAIR_THIN:
                twice.append((a, b, why))
    files = {k[0][0] for k in keys if k is not None}
    out: List[str] = []
    noted: Dict[Tuple[str, str], int] = {}
    for ln, k in zip(lines, keys):
        if k is None:
            out.append(ln)
            continue
        (f, n, h), start = k
        b = own.get((f, h)) or next(
            (o for o in own.values() if o.hash == h and pair(o.file, f)[0] == PAIR_COPY),
            None)
        if b is None:
            out.append(ln)
            twin = next(((o, w) for o in own.values() if o.hash == h for kd, w in
                         [pair(o.file, f)] if kd in (PAIR_THIN, PAIR_APART)), None)
            if twin is not None:
                out.append(twin_text(f, *twin))
            continue
        copy = ("" if f == b.file else
                f", the same row as {row_token(b.shown)}")
        out.append(f"{BOOKED_PREFIX} ({row_token(f'{f}:{n}:{h}')} at "
                   f"{b.where}{copy}): {ln[start:].strip()}")
        noted[(f, h)] = len(out)
    left = {k[0][0] for k in keys if k is not None and (k[0][0], k[0][2]) not in noted}
    # Each ATTENTION after the later of its two notes, the last placed first.
    for at, a, b, why in sorted(((max(noted[(a.file, a.hash)], noted[(b.file, b.hash)]),
                                  a, b, why) for a, b, why in twice),
                                key=lambda t: -t[0]):
        out.insert(at, twice_text(a, b, why))
    out = [ln for ln in out if unbooked_advice_file(ln, files) in (None, *left)]
    if out == lines:
        return None
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def booked_copies(text: str) -> List[str]:
    """What the run says of each copy `booked_text` booked in a stage's
    .diag `text`: a row of another export with the booked row's hash
    (the same cells), the two exports copies of one account's statement,
    booked by the one line. Said, never cleared in silence (backlog
    TJ-6004)."""
    out: List[str] = []
    for ln in text.splitlines():
        if not ln.startswith(BOOKED_PREFIX + " ("):
            continue
        m = _NOTE_COPY.match(ln, len(BOOKED_PREFIX) + 1)
        if m is not None:
            out.append(f"{m['where']} books {m['first']} and its copy "
                       f"{m['copy']}, the same cells in an overlapping export "
                       f"of the same broker account: one row, booked once")
    return out


def matched_in(diags: Iterable[Path]) -> Set[Tuple[str, str]]:
    """The (file, hash) of every row the parses' .diag files say was
    booked by hand (`booked_text`'s notes)."""
    out: Set[Tuple[str, str]] = set()
    for d in diags:
        try:
            lines = Path(d).read_text(errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            if not ln.startswith(BOOKED_PREFIX + " ("):
                continue
            m = _NOTE_KEY.match(ln, len(BOOKED_PREFIX) + 1)
            parts = row_key_parts(row_token_text(m)) if m is not None else None
            if parts is not None:
                out.add((parts[0], parts[2]))
    return out


def unmatched(bookings: Iterable[Booking],
              matched: Set[Tuple[str, str]]) -> List[Booking]:
    """The bookings whose row (file and hash) no parse of the run left
    UNBOOKED (`matched_in`)."""
    return [b for b in bookings if (b.file, b.hash) not in matched]
