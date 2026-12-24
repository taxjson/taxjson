"""`tjs format-map`: lay ticker.map out in keyword groups.

The ticker.map counterpart of `tjs format` (lib/config_template): a
short `## ` header saying what the file is, then the rules in groups in a
fixed order, each under a `## --- <Group> ---` heading and a line or two
naming its keywords:

  Spellings                 GLOBAL, and RENAME without a date (it is GLOBAL)
  Listings of one security  TOBASE, DISTINCT
  Clean-up                  DELETE
  Dated events              legacy: RENAME with a date, JOURNAL (only when
                            the file has one; format_map(migrate=True)
                            moves them out)
  Lookups                   QUOTE, EXTRACT, CRYPTO, T1135, SIMILAR and the
                            market lists (STABLE ... VENUE)
  Retired                   TRADINGVIEW (only when the file has one)
  Unrecognized              lines taxjson cannot use (only when present)

Dated events are not standing truths: a journal and a ticker change are
.tt lines of an account, date first (lib/dated_events). `format_map(text,
migrate=True)` — what `tjs format-map` does — rewrites each `JOURNAL
A B` as `TOBASE A B` (what it means now) and moves each dated `RENAME OLD
NEW YYYY-MM-DD [late=...]` out of the map (FormatResult.moved: the .tt
line `RENAME YYYY-MM-DD OLD NEW [late=...]` with its comments, which the
command writes to an account's renames.tt). The result must mean the
same: the map's tables with the JOURNAL pairs as TOBASE and without the
moved lines, plus the moved lines read back as .tt declarations.

Rules:

- Within a group the lines keep the user's order (EXTRACT's first match
  wins, so order can matter); duplicates (the same rule in any letter
  case and the same inline note, no comment of their own) are dropped
  and reported, the first line kept.
- A rule line is normalised: the keyword upper case, one space between
  fields (EXTRACT keeps `desc | CUR | SYM`), an inline `# note` kept two
  spaces after it. The symbols are left as written.
- A comment block directly above a line (no blank line between) moves
  with it; so does a block directly below one when a blank line ends it
  (a note on the line above). A commented-out rule (`# GLOBAL A B`, one
  `#`, a keyword in upper case, and a line taxjson would accept) is a
  comment: above a rule it moves with that rule; on its own it goes to its
  keyword's group, the prose directly above it with it. A free-standing
  comment block stays in the group whose heading it sits under; in a file
  never formatted, it goes before the rule that follows it (to that rule's
  group), or after the last rule; one before every rule stays at the top,
  under the header. Comment lines are kept byte for byte (trailing blanks
  dropped). `## ` lines this module writes, and the comment text earlier
  taxjson versions wrote (lib/ticker_map_legacy: recognised by hash, line
  by line or a paragraph at a time, re-wrapped or re-cased, the user's
  own lines in the same block kept), are regenerated. A paragraph the
  user edited is kept whole (FormatResult.edited_headers), and so is a
  comment that still describes JOURNAL or a dated RENAME as a map rule
  (FormatResult.dated_comments): `tjs format-map` names each.
- A line whose rule is not in the map (no keyword, malformed, a second
  target or lookup value for one symbol) is kept exactly as written, with
  its comments, in the Unrecognized group at the end (after the line it
  contradicts, so that one still wins). A contradiction that keeps both
  rules (a rename cycle, a DISTINCT pair the renames join, a repeated
  dated RENAME) leaves the lines in their groups; format_map reports
  every problem either way.
- The result must parse to the same map (every rule, lookup and dated
  rename, and the same number of problems) and keep every comment line,
  or FormatError is raised and nothing should be written.
"""
from __future__ import annotations

import re
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from taxjson.lib.config_template import DOC_WIDTH
from taxjson.lib.ticker_map_legacy import (is_legacy_line as _is_legacy,
                                           is_legacy_paragraph, near_legacy)
from taxjson.lib.ticker_map import (RENAME_KEYWORDS, RETIRED_KEYWORDS,
                                    SIDE_KEYWORDS, TICKER_MAP_NAME,
                                    side_rules_from_text)

PROSE = "## "

SPELLINGS = "Spellings"
LISTINGS = "Listings of one security"
CLEANUP = "Clean-up"
DATED = "Dated events"
LOOKUPS = "Lookups"
RETIRED = "Retired"
UNRECOGNIZED = "Unrecognized"

# (group, its keywords, its intro, its (form, meaning) lines): the text
# under its heading. Every ticker.map keyword is in exactly one group
# (tests check it against RENAME_KEYWORDS + SIDE_KEYWORDS +
# RETIRED_KEYWORDS). RENAME is listed under Dated events; an undated one
# is filed under Spellings (it means GLOBAL: _rule_group).
Doc = Tuple[str, Tuple[Tuple[str, str], ...]]
GROUPS: Tuple[Tuple[str, Tuple[str, ...], Doc], ...] = (
    (SPELLINGS, ("GLOBAL",), ("", (
        ("GLOBAL FROM TO", "FROM is another spelling of TO, in every stage "
         "(an odd broker ticker, an internal code, a coin alias)"),
        ("RENAME FROM TO", "the same (a RENAME without a date)"),
    ))),
    (LISTINGS, ("TOBASE", "DISTINCT"), ("", (
        ("TOBASE FROM TO", "two listings of one security: one cost pool "
         "(in the base currency)"),
        ("DISTINCT A B", "two look-alike listings that are separate "
         "securities"),
    ))),
    (CLEANUP, ("DELETE",), ("", (
        ("DELETE SYMBOL", "drop every row of a symbol that is no real "
         "security (a broker artifact)"),
    ))),
    (DATED, ("RENAME", "JOURNAL"), (
        "Legacy: dated events now go in a .tt file of an account, date "
        "first (`RENAME YYYY-MM-DD OLD NEW`, `JOURNAL YYYY-MM-DD FROM TO "
        "QTY`); `tjs format-map --write` moves these lines.", (
            ("RENAME OLD NEW YYYY-MM-DD [late=fold|late=separate]",
             "a ticker change on that date"),
            ("JOURNAL FROM TO", "read as TOBASE FROM TO"),
        ))),
    (LOOKUPS, ("QUOTE", "EXTRACT", "CRYPTO", "T1135", "SIMILAR", "STABLE",
               "SPLITSHARE", "INDEXOPT", "SECFUT", "EVENING", "MULT",
               "VENUE", "WITHHOLD"),
     ("They change no symbol in the books.", (
         ("QUOTE SYMBOL YAHOO_SYMBOL [RATIO]",
          "the Yahoo spelling a price lookup uses"),
         ("EXTRACT DESCRIPTION WORDS | CURRENCY | SYMBOL",
          "the symbol of a broker row with these words"),
         ("CRYPTO SYMBOL YAHOO_ID", "a coin's Yahoo id"),
         ("T1135 SYMBOL COUNTRY [CAT]",
          "the T1135 domicile (and category) of a symbol (Canada)"),
         ("SIMILAR A B [C ...]", "look-alike funds, kept as separate "
          "securities: a loss on one with another bought in the window "
          "is flagged"),
         ("STABLE SYMBOL USD|NO", "a US-dollar stablecoin, or not one"),
         ("SPLITSHARE ROOT [NO]", "a Canadian split-share corporation"),
         ("INDEXOPT ROOT [NO]", "a broad-based index option root (US)"),
         ("SECFUT ROOT [NO]", "a security future's root: not a §1256 "
          "contract (US)"),
         ("EVENING ROOT [NO]", "an option root with a Cboe evening session"),
         ("MULT SYMBOL N", "an option's contract size"),
         ("VENUE IBCODE SUFFIX|NO", "an IB listing exchange and its suffix"),
         ("WITHHOLD SYMBOL PERCENT [since=DATE]", "the payer's withholding "
          "rate on a dividend an export gives net only"),
     ))),
    (RETIRED, tuple(RETIRED_KEYWORDS), ("", (
        ("TRADINGVIEW ...", "the removed TradingView export: taxjson "
         "ignores the line; delete it"),
    ))),
    (UNRECOGNIZED, (), (
        "Lines taxjson cannot use, kept as written: `tjs run` refuses "
        "the map until each is fixed (`tjs format-map` names the "
        "problem of each).", ())),
)
GROUP_NAMES = tuple(g for g, _k, _d in GROUPS)
# Shown only when they hold something.
OPTIONAL_GROUPS = (DATED, RETIRED, UNRECOGNIZED)
KEYWORD_GROUP: Dict[str, str] = {kw: g for g, kws, _d in GROUPS
                                 for kw in kws}
ALL_KEYWORDS = RENAME_KEYWORDS + SIDE_KEYWORDS + tuple(RETIRED_KEYWORDS)

HEADER = (
    "ticker.map: standing truths about the securities in your books, one "
    "rule per line, in groups: a spelling to read as another symbol, two "
    "listings that are one security (or are not), a symbol to drop, and "
    "lookups an export cannot give. A ticker change or a journal on a date "
    "is an event: a .tt line of the account (docs/settings.md). Optional: "
    "a run needs no rule here. Symbols are case-insensitive; a note goes "
    "after `#`; a line starting `# KEYWORD` is a rule switched off (delete "
    "the `# ` to use it). `tjs format-map` keeps this layout, and a "
    "comment directly above a line moves with it. Every keyword: "
    "docs/settings.md, ticker.map.")


def _prose(text: str, indent: str = "") -> List[str]:
    """`text` as `## ` lines, wrapped (lib/config_template's width)."""
    return [PROSE + indent + ln for ln in textwrap.wrap(
        text, DOC_WIDTH - len(indent), break_long_words=False,
        break_on_hyphens=False)]


def header_text() -> str:
    """The header a map starts with (`## ` lines), newline-terminated."""
    return "\n".join(_prose(HEADER)) + "\n"


def _doc_lines(doc: Doc) -> List[str]:
    """A group's text: its intro, then each form with its meaning beside
    it (wrapped under itself)."""
    intro, entries = doc
    out = _prose(intro) if intro else []
    w = max((len(f) for f, _m in entries), default=0)
    for form, mean in entries:
        lines = _prose(mean, " " * (w + 2))
        out.append(PROSE + form.ljust(w + 2) + lines[0][len(PROSE) + w + 2:])
        out += lines[1:]
    return out


def heading(group: str) -> str:
    return f"{PROSE}--- {group} ---"


_HEADINGS = {heading(g): g for g in GROUP_NAMES}
# Every `## ` line this module writes (regenerated, never kept as a note).
_OWN_LINES = frozenset(
    _prose(HEADER) + list(_HEADINGS)
    + [ln for _g, _k, doc in GROUPS for ln in _doc_lines(doc)])

# Comment text earlier taxjson versions wrote (every `tjs init`
# template, the earliest projects' header, `tjs migrate`'s): template
# text, regenerated as the current header instead of kept as the user's
# note — lib/ticker_map_legacy, by hash. Their commented-out example rules
# are not template text: those are kept like the user's own. A bare `#`
# line beside a dropped line goes with it. When the HEADER or a group's
# text changes, add the old text to that module's fixture.


class FormatError(ValueError):
    """The map cannot be laid out without changing what it means or
    losing a comment; str(e) is the user-facing reason."""


# ------------------------------------------------------------ lines

def _split_lines(text: str) -> List[str]:
    """The map's lines as the parser numbers them (split at newlines
    only), a BOM and trailing blanks dropped."""
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln.rstrip() for ln in lines]


def _accepted(line: str) -> bool:
    """Would taxjson read `line`, alone in a map, without a problem?"""
    from taxjson.lib.ticker_map_rules import _parse_map_text
    return not _parse_map_text(line + "\n", TICKER_MAP_NAME)[1]


def commented_rule(line: str) -> Optional[str]:
    """The keyword of a commented-out rule (`# GLOBAL A B`: one `#`, a
    keyword in upper case, and a line taxjson accepts once the `# ` is
    deleted), or None for prose."""
    st = line.strip()
    if not st.startswith("#") or st.startswith("##"):
        return None
    body = st[1:].strip()
    toks = body.split()
    if len(toks) < 2 or toks[0] not in ALL_KEYWORDS:
        return None
    if toks[0] in RETIRED_KEYWORDS:
        return toks[0]
    return toks[0] if _accepted(body) else None


def _switched_off(line: str) -> Optional[str]:
    """commented_rule, except an earlier template's line (its
    `#   CRYPTO  SYMBOL YAHOO_ID` describes the keyword: it is that
    template's text, not an example)."""
    kw = commented_rule(line)
    return None if kw is None or _is_legacy(line) else kw


def normalise_rule(line: str) -> str:
    """A rule line laid out: the keyword upper case, one space between
    fields (EXTRACT: `KEYWORD desc | CUR | SYM`, the description's own
    spacing kept), an inline `# note` two spaces after it."""
    code, hash_, note = line.partition("#")
    toks = code.split()
    kw = toks[0].upper()
    if kw == "EXTRACT":
        body = code.strip()[len(toks[0]):]
        out = kw + " " + " | ".join(p.strip() for p in body.split("|"))
    else:
        out = " ".join([kw] + toks[1:])
    if hash_:
        out += "  #" + note.rstrip()
    return out


def _duplicate_key(line: str) -> str:
    """What makes two laid-out rule lines duplicates: the rule in any
    letter case (ticker.map reads symbols upper case and EXTRACT's words
    in any case, so `EXTRACT words | CAD | zyab.TO` repeats `... |
    ZYAB.TO`: backlog TJ-4600), its inline note as written. Two lines
    whose values differ only in case where case matters (a QUOTE Yahoo
    symbol, a CRYPTO id) are a problem the parser names, never dropped.
    A GLOBAL or DISTINCT line whose two symbols differ only in case reads
    its symbols as written (backlog TJ-4606): its case is kept."""
    code, hash_, note = line.partition("#")
    toks = code.split()
    if (len(toks) == 3 and toks[0].upper() in ("GLOBAL", "DISTINCT")
            and toks[1] != toks[2] and toks[1].upper() == toks[2].upper()):
        return " ".join([toks[0].upper(), *toks[1:]]) + hash_ + note
    return code.upper() + hash_ + note


def _rule_group(keyword: str, line: str) -> str:
    if keyword == "RENAME":
        code = line.split("#", 1)[0].split()
        return DATED if len(code) > 3 else SPELLINGS
    return KEYWORD_GROUP[keyword]


# ------------------------------------------------------------ items

@dataclass
class Item:
    """One unit that moves as a whole: a rule (live or commented out)
    with the comment lines above and below it, or a free-standing
    comment block (`note`)."""
    kind: str                 # rule | commented | note | bad | retired
    seq: int                  # source order
    line: str = ""            # the line itself, as it will be written
    lineno: int = 0           # its line number in the source (1-based)
    above: List[str] = field(default_factory=list)
    below: List[str] = field(default_factory=list)
    group: str = ""
    heading: Optional[str] = None    # the group heading it sat under

    def lines(self) -> List[str]:
        return self.above + ([self.line] if self.line else []) + self.below

    def starts_with_comment(self) -> bool:
        return bool(self.above) or self.kind in ("commented", "note")

    def ends_with_comment(self) -> bool:
        return bool(self.below) or self.kind in ("commented", "note")

    def bare_commented(self) -> bool:
        return (self.kind == "commented" and not self.above
                and not self.below)


@dataclass
class Moved:
    """A dated RENAME line `format_map(migrate=True)` moved out of the
    map: its .tt line (date first, the inline note kept) with the comment
    lines that moved with it, ready for an account's renames.tt."""
    old: str
    new: str
    date: str
    late: str
    tt_line: str                # `RENAME <date> OLD NEW [late=..]  # note`
    comments: List[str]         # the comment lines above / below it
    commented: bool = False     # a switched-off rule (`# RENAME ...`)
    lineno: int = 0

    def lines(self) -> List[str]:
        return list(self.comments) + [
            ("# " + self.tt_line) if self.commented else self.tt_line]


@dataclass
class FormatResult:
    text: str
    changed: bool
    counts: Dict[str, int]                 # live lines per group
    problems: List[str]                    # what `tjs run` refuses
    duplicates: List[Tuple[int, str]]      # (line number, line) dropped
    retired: int                           # live lines in Retired
    preamble: int                          # free-standing blocks kept at the top
    # migrate=True: the dated RENAME lines moved out (for .tt files) and
    # the JOURNAL lines rewritten as TOBASE (line numbers).
    moved: List[Moved] = field(default_factory=list)
    journals: List[int] = field(default_factory=list)
    # A commented-out example an earlier `tjs init` wrote (a dated
    # RENAME), dropped by the migration.
    dropped_examples: List[str] = field(default_factory=list)
    # Comment lines of an earlier taxjson header replaced by the current
    # one; the first line of each comment run kept because it looks like
    # such a header edited (an Info line); the first line of each comment
    # block that still describes JOURNAL or a dated RENAME as a map rule
    # (migrate=True, once the map has no problem: an Info line).
    regenerated: int = 0
    edited_headers: List[str] = field(default_factory=list)
    dated_comments: List[str] = field(default_factory=list)

    @property
    def migration_pending(self) -> bool:
        return bool(self.moved or self.journals or self.dropped_examples)


def _problems(text: str) -> Tuple[List[str], Dict[int, str], set]:
    """(every problem `tjs run` refuses the map for, {line number:
    the problem} of each line whose rule is not in the map, the line
    numbers a problem or a no-op note starts with)."""
    from taxjson.lib.ticker_map_rules import _parse_map_text
    dropped: List[str] = []
    _tm, problems, notes = _parse_map_text(text, TICKER_MAP_NAME, dropped)
    at = re.compile(re.escape(TICKER_MAP_NAME) + r":(\d+): ")
    lines: Dict[int, str] = {}
    for p in dropped:
        m = at.match(p)
        if m:
            lines.setdefault(int(m.group(1)), p)
    named = {int(m.group(1)) for m in map(at.match, problems + notes) if m}
    return problems, lines, named


# The most lines one earlier template paragraph can span (re-wrapped
# narrower than it was written): a longer stretch is never compared.
_SPAN_MAX = 40


def _legacy_spans(run: List[str]) -> List[Tuple[int, int]]:
    """The stretches [a, b) of a run of comment lines that are each a
    whole paragraph (or header) of an earlier template, compared as text
    (lib/ticker_map_legacy.is_legacy_paragraph: re-wrapped or re-cased
    still counts), the longest first from each line."""
    out = []
    a = 0
    while a < len(run):
        for b in range(min(len(run), a + _SPAN_MAX), a, -1):
            if is_legacy_paragraph(run[a:b]):
                out.append((a, b))
                a = b
                break
        else:
            a += 1
    return out


@dataclass
class _Scan:
    """_scan_template's result."""
    kept: List[Optional[str]]   # the lines, template text as None
    regenerated: int            # comment lines of an earlier template
    edited: List[List[str]]     # runs kept: an earlier paragraph edited
    legacy: List[bool]          # dropped as an earlier template's text


def _scan_template(lines: List[str]) -> _Scan:
    """`lines` with the template's own comment lines replaced by None: a
    `## ` line this module writes (a group heading is kept: it marks
    where a free-standing block sits), and the text of an earlier
    template (lib/ticker_map_legacy) in a run of comment lines (between
    bare `#` lines, commented-out rules or the block's ends): the whole
    run when every line is a template line, else each stretch that is a
    whole template paragraph — the user's own lines in the run kept —
    with the bare `#` lines beside it. A run whose remaining text holds
    most of an earlier paragraph (one the user edited) is kept whole and
    named in `edited`."""
    out: List[Optional[str]] = list(lines)
    edited: List[List[str]] = []

    def comment(i: int) -> bool:
        return lines[i].strip().startswith("#")

    def bare(i: int) -> bool:
        return lines[i].strip() == "#"

    def rule(i: int) -> bool:
        return bool(_switched_off(lines[i]))

    def own(i: int) -> bool:
        st = lines[i].strip()
        return st in _OWN_LINES and st not in _HEADINGS

    for i in range(len(lines)):
        if own(i):
            out[i] = None
    dropped = [False] * len(lines)
    i = 0
    while i < len(lines):
        if not comment(i) or out[i] is None or bare(i) or rule(i) \
                or lines[i].strip() in _HEADINGS:
            i += 1
            continue
        j = i
        while (j < len(lines) and comment(j) and not bare(j)
               and out[j] is not None and not rule(j)
               and lines[j].strip() not in _HEADINGS):
            j += 1
        if all(_is_legacy(lines[k]) for k in range(i, j)):
            drop = list(range(i, j))
        else:
            drop = [i + k for a, b in _legacy_spans(lines[i:j])
                    for k in range(a, b)]
            rest = [lines[k] for k in range(i, j) if k not in drop]
            # (compared with the current layout's own `## ` lines beside
            # it: an earlier `## ` header shares its first lines)
            a, b = i, j
            while a > 0 and own(a - 1):
                a -= 1
            while b < len(lines) and own(b):
                b += 1
            if near_legacy(lines[a:i] + rest + lines[j:b]):
                edited.append(lines[i:j])
                drop = []
        for k in drop:
            out[k] = None
            dropped[k] = True
        i = j
    legacy = list(dropped)
    for i in range(len(lines)):
        if out[i] is None or not bare(i):
            continue
        for step in (-1, 1):
            j = i + step
            while 0 <= j < len(lines) and comment(j) and bare(j):
                j += step
            if 0 <= j < len(lines) and dropped[j]:
                out[i] = None
                legacy[i] = True
                break
    return _Scan(out, sum(dropped), edited, legacy)


def _drop_template(lines: List[str]) -> List[Optional[str]]:
    """_scan_template's lines."""
    return _scan_template(lines).kept


def _items(text: str) -> List[Item]:
    """The items of a map's text, each with its group."""
    lines = _split_lines(text)
    scan = _scan_template(lines)
    kept = scan.kept
    unusable = _problems(text)[1]
    items: List[Item] = []
    pending: List[str] = []
    after: Optional[Item] = None       # the live line just above pending
    last_live: Optional[Item] = None   # the line directly above
    heading_now: Optional[str] = None
    seq = 0

    def nxt() -> int:
        nonlocal seq
        seq += 1
        return seq

    def flush() -> None:
        nonlocal pending, after
        block, pending = pending, []
        owner, after = after, None
        if not block:
            return
        crs = [i for i, ln in enumerate(block) if _switched_off(ln)]
        if not crs:
            if owner is not None:
                owner.below = block
            else:
                items.append(Item("note", nxt(), above=block,
                                  heading=heading_now))
            return
        start = 0
        last = None
        for i in crs:
            kw = _switched_off(block[i])
            last = Item("commented", nxt(), line=block[i],
                        above=block[start:i],
                        group=_rule_group(kw, block[i][block[i].index("#")
                                                       + 1:]),
                        heading=heading_now)
            items.append(last)
            start = i + 1
        last.below = block[start:]

    for lineno, ln in enumerate(kept, 1):
        if ln is None:
            if scan.legacy[lineno - 1]:
                # Where an earlier header was, a block ends (a note of
                # the user's on the other side stays where it was).
                flush()
                last_live = None
            continue
        st = ln.strip()
        if not st or st in _HEADINGS:
            flush()
            last_live = None
            if st:
                heading_now = _HEADINGS[st]
            continue
        if st.startswith("#"):
            if not pending:
                after = last_live
            pending.append(ln)
            last_live = None
            continue
        kw = st.split("#", 1)[0].split()
        kw = kw[0].upper() if kw else ""
        # The examples `tjs init` writes stay in their keyword's
        # group: a line appended at the end of the map took the Lookups
        # examples above it along as its comment (backlog TJ-0047).
        ex = [i for i, c in enumerate(pending) if c.strip() in _INIT_EXAMPLES]
        if ex:
            rest, pending = pending[ex[-1] + 1:], pending[:ex[-1] + 1]
            flush()
            pending = rest
        if lineno in unusable or kw not in ALL_KEYWORDS:
            item = Item("bad", nxt(), line=ln, lineno=lineno,
                        group=UNRECOGNIZED)
        elif kw in RETIRED_KEYWORDS:
            item = Item("retired", nxt(), line=st, lineno=lineno,
                        group=RETIRED)
        else:
            item = Item("rule", nxt(), line=normalise_rule(st),
                        lineno=lineno, group=_rule_group(kw, st))
        item.above, pending, after = pending, [], None
        item.heading = heading_now
        items.append(item)
        last_live = item
    flush()
    _place_notes(items)
    return items


def _place_notes(items: List[Item]) -> None:
    """The group of each free-standing block: the heading it sits under;
    else, before every rule, none (the top of the file); else the group
    of the rule after it, or of the last rule."""
    rules = [it for it in items if it.kind != "note"]
    for it in items:
        if it.kind != "note":
            continue
        if it.heading is not None:
            it.group = it.heading
            continue
        before = [r for r in rules if r.seq < it.seq]
        later = [r for r in rules if r.seq > it.seq]
        if not before:
            it.group = ""
        else:
            it.group = (later[0] if later else before[-1]).group


# ------------------------------------------------------------ render

def _render(items: List[Item]) -> str:
    out: List[str] = _prose(HEADER)
    for it in items:
        if it.group == "":
            out += [""] + it.lines()
    for group, _kws, doc in GROUPS:
        members = [it for it in items if it.group == group]
        if group in OPTIONAL_GROUPS and not members:
            continue
        out += ["", heading(group)] + _doc_lines(doc)
        prev: Optional[Item] = None
        for it in sorted(members, key=lambda x: x.seq):
            if prev is None:
                out.append("")
            elif not (prev.bare_commented() and it.bare_commented()) and (
                    it.starts_with_comment() or prev.ends_with_comment()):
                out.append("")
            out += it.lines()
            prev = it
    return "\n".join(out) + "\n"


# ------------------------------------------------------------ meaning

def meaning(text: str) -> tuple:
    """What a map's text means to taxjson: every rename table, DELETE,
    DISTINCT, dated rename (in order, without its line number), lookup
    and market-list entry (EXTRACT in order), how many problems, no-op
    notes and retired lines it has, and its case pairs (last: callers
    index the rest)."""
    from taxjson.lib.ticker_map_rules import _parse_map_text
    tmap, problems, notes = _parse_map_text(text, TICKER_MAP_NAME)
    side = side_rules_from_text(text, TICKER_MAP_NAME)
    return (tmap.glob, tmap.tobase, tmap.journal, frozenset(tmap.delete),
            frozenset(tmap.distinct),
            tuple((d.old, d.new, d.date, d.late) for d in tmap.dated),
            frozenset(tmap.undated_rename), frozenset(tmap.lookup_named),
            side.quote, side.crypto, tuple(side.extract), side.t1135,
            side.t1135_category,
            tuple(s for s, _w, _l in side.similar),
            side.stable, side.splitshare, side.indexopt, side.secfut,
            side.evening,
            side.mult, side.venue,
            tuple(sorted((k, tuple((sn, r) for sn, r, _w, _l in v))
                         for k, v in side.withhold.items())),
            len(problems), len(notes),
            len(side.problems), len(side.retired),
            tuple(sorted(tmap.case_spellings.items())))


def _comment_lines(text: str) -> Counter:
    """Every comment the user wrote: whole comment lines and the `#...`
    of a line, template text left out."""
    out: Counter = Counter()
    for ln in _drop_template(_split_lines(text)):
        if ln is None or "#" not in ln:
            continue
        st = ln.strip()
        if st in _HEADINGS:
            continue
        out[st if st.startswith("#") else st[st.index("#"):]] += 1
    return out


# Commented-out dated RENAME examples earlier `tjs init` templates
# wrote (their own text, not the user's): the migration drops them.
_OLD_EXAMPLES = frozenset({"# RENAME OLDQ.US NEWQ.US 2024-06-10"})


def _rule_body(it: "Item") -> str:
    """The rule text of a live or commented-out rule item (no `#`)."""
    ln = it.line.strip()
    if it.kind == "commented":
        ln = ln[1:].strip()
    return ln


def _migrate_items(items: List["Item"]
                   ) -> Tuple[List["Item"], List[Moved], List[int],
                              List[str], List[str]]:
    """(items kept, dated RENAME lines moved out, line numbers of the
    JOURNAL lines rewritten as TOBASE (0 for a switched-off one), init
    examples dropped, the switched-off rule lines rewritten or moved as
    they were written). A switched-off rule inside another rule's comment
    block (`# JOURNAL A B` directly above a line) is migrated in place
    the same way."""
    from taxjson.lib.rename_decl import parse_rename_tail
    kept: List[Item] = []
    moved: List[Moved] = []
    journals: List[int] = []
    examples: List[str] = []
    switched: List[str] = []

    def as_tobase(body: str) -> str:
        code, hash_, note = body.partition("#")
        toks = code.split()
        return normalise_rule("TOBASE" + code.strip()[len(toks[0]):]
                              + (hash_ + note if hash_ else ""))

    def as_tt(body: str) -> Optional[Tuple[str, str, str, str, str]]:
        """(old, new, date, late, .tt line) of a dated RENAME's text."""
        code, hash_, note = body.partition("#")
        toks = code.split()
        try:
            date, late = parse_rename_tail(toks[3:])
        except ValueError:
            return None
        old, new = toks[1].upper(), toks[2].upper()
        return (old, new, date, late,
                f"RENAME {date} {old} {new}"
                + (f" late={late}" if late else "")
                + (f"  #{note.rstrip()}" if hash_ else ""))

    def fix_block(lines: List[str]) -> List[str]:
        out = []
        for ln in lines:
            kw = _switched_off(ln)
            body = ln.strip()[1:].strip()
            if kw == "JOURNAL":
                switched.append(ln.strip())
                journals.append(0)
                out.append("# " + as_tobase(body))
                continue
            if kw == "RENAME" and len(body.split("#")[0].split()) > 3:
                if ln.strip() in _OLD_EXAMPLES:
                    examples.append(ln.strip())
                    continue
                tt = as_tt(body)
                if tt is not None:
                    switched.append(ln.strip())
                    moved.append(Moved(*tt, comments=[], commented=True))
                    continue
            out.append(ln)
        return out

    for it in items:
        it.above = fix_block(it.above)
        it.below = fix_block(it.below)
        if it.kind not in ("rule", "commented"):
            kept.append(it)
            continue
        body = _rule_body(it)
        code = body.split("#", 1)[0]
        toks = code.split()
        kw = toks[0].upper() if toks else ""
        if kw == "JOURNAL":
            if it.kind == "commented":
                switched.append(it.line.strip())
            new = as_tobase(body)
            it.line = new if it.kind == "rule" else "# " + new
            it.group = LISTINGS
            journals.append(it.lineno)
            kept.append(it)
            continue
        if kw == "RENAME" and len(toks) > 3:
            if it.kind == "commented" and it.line.strip() in _OLD_EXAMPLES \
                    and not it.above and not it.below:
                examples.append(it.line.strip())
                continue
            tt = as_tt(body)
            if tt is None:
                kept.append(it)         # Unrecognized: left as written
                continue
            if it.kind == "commented":
                switched.append(it.line.strip())
            prose = []
            for ln in it.above + it.below:
                kw2 = _switched_off(ln)
                if kw2:
                    # A switched-off map rule beside it stays in the map.
                    kept.append(Item("commented", it.seq, line=ln,
                                     group=_rule_group(
                                         kw2, ln[ln.index("#") + 1:]),
                                     heading=it.heading))
                else:
                    prose.append(ln)
            moved.append(Moved(*tt, comments=prose,
                               commented=it.kind == "commented",
                               lineno=it.lineno))
            continue
        kept.append(it)
    return kept, moved, journals, examples, switched


def _migrated_meaning(text: str) -> tuple:
    """meaning() of a map once migrated: the JOURNAL pairs read as TOBASE
    (they already are, in `tobase`) and no JOURNAL / dated RENAME line."""
    m = list(meaning(text))
    m[2] = {}            # journal
    m[5] = ()            # dated
    return tuple(m)


def format_map(text: str, migrate: bool = False) -> FormatResult:
    """Lay a ticker.map's text out in groups (module docstring); with
    `migrate`, rewrite its JOURNAL lines as TOBASE and move its dated
    RENAME lines out (FormatResult.moved). Raises FormatError when the
    result would mean something else or lose a comment (nothing should
    then be written)."""
    original = text
    if text.startswith("\ufeff"):
        text = text[1:]
    items = _items(text)
    moved: List[Moved] = []
    journals: List[int] = []
    examples: List[str] = []
    switched: List[str] = []
    if migrate:
        if _problems(text)[0]:
            # A map `tjs run` refuses has no single meaning to keep.
            migrate = False
        else:
            items, moved, journals, examples, switched = \
                _migrate_items(items)
    named = _problems(text)[2]
    seen: Dict[str, int] = {}
    dups: List[Tuple[int, str]] = []
    kept: List[Item] = []
    for it in items:
        # (a line a problem or note names is never dropped: a repeated
        # dated RENAME is booked twice, a no-op line is counted)
        key = _duplicate_key(it.line)
        if (it.kind == "rule" and not it.above and not it.below
                and it.lineno not in named):
            if key in seen:
                dups.append((it.lineno, it.line))
                continue
            seen[key] = it.lineno
        elif it.kind == "rule":
            seen.setdefault(key, it.lineno)
        kept.append(it)
    new = _render(kept)
    if migrate and (moved or journals or examples):
        if (meaning(new) != _migrated_meaning(text)
                or _moved_meaning(moved) != _parse_dated(text)):
            raise FormatError(
                "moving the dated events out of the map would change what "
                "it means — please report this")
    elif meaning(new) != meaning(text):
        raise FormatError(
            "laying the map out in groups would change what it means "
            "(two lines whose order matters are in different groups) — "
            "fix the problems `tjs run` reports, then format it again")
    moved_comments: Counter = Counter()
    for mv in moved:
        for ln in mv.comments:
            moved_comments[ln.strip()] += 1
        if "#" in mv.tt_line and not mv.commented:
            moved_comments["#" + mv.tt_line.split("#", 1)[1]] += 1
    lost = (_comment_lines(text)
            - Counter(ln[ln.index("#"):] for _n, ln in dups if "#" in ln)
            - _comment_lines(new) - moved_comments
            - Counter(switched) - Counter(examples))
    if lost:
        raise FormatError(
            f"laying the map out would lose comment text "
            f"({next(iter(lost))!r}) — please report this")
    counts = {g: sum(1 for it in kept if it.group == g
                     and it.kind in ("rule", "bad", "retired"))
              for g in GROUP_NAMES}
    scan = _scan_template(_split_lines(text))
    edited_lines = {ln.strip() for run in scan.edited for ln in run}
    return FormatResult(
        text=new, changed=new != original,
        counts=counts, problems=_problems(text)[0], duplicates=dups,
        retired=counts[RETIRED],
        preamble=sum(1 for it in kept if it.group == ""),
        moved=moved, journals=journals, dropped_examples=examples,
        regenerated=scan.regenerated,
        edited_headers=[run[0].strip() for run in scan.edited],
        dated_comments=([b[0] for b in _dated_comment_blocks(new)
                         if not edited_lines & set(b)] if migrate else []))


# A comment that describes a dated event as a ticker.map rule: the
# keyword JOURNAL, or a RENAME with a date after its two symbols.
_DATED_DOC = re.compile(r"\bJOURNAL\b|\bRENAME\s+\S+\s+\S+\s+"
                        r"(?:\d{4}-\d\d-\d\d|YYYY-MM-DD)\b")


def _dated_comment_blocks(text: str) -> List[List[str]]:
    """The comment blocks of a formatted map (its whole comment lines in
    a row; `## ` lines this module writes and switched-off rules left
    out) that mention JOURNAL or a dated RENAME: since dated events left
    the map they describe the legacy rules (lib/dated_events)."""
    out: List[List[str]] = []
    cur: List[str] = []
    for ln in _split_lines(text) + [""]:
        st = ln.strip()
        if (st.startswith("#") and st not in _OWN_LINES
                and st not in _HEADINGS and not _switched_off(st)):
            cur.append(st)
            continue
        if cur and _DATED_DOC.search(" ".join(c.lstrip("#") for c in cur)):
            out.append(cur)
        cur = []
    return out


def _parse_dated(text: str) -> tuple:
    """The map's dated RENAME declarations in order (the parser's)."""
    from taxjson.lib.ticker_map_rules import _parse_map_text
    tm = _parse_map_text(text, TICKER_MAP_NAME)[0]
    return tuple((d.old, d.new, d.date, d.late) for d in tm.dated)


def _moved_meaning(moved: List[Moved]) -> tuple:
    """The live moved lines read back as .tt RENAME declarations."""
    from taxjson.lib.tt_format import parse_rename_line
    out = []
    for mv in moved:
        if mv.commented:
            continue
        r = parse_rename_line(mv.tt_line)
        out.append((r["old"], r["new"], r["date"], r["late"]))
    return tuple(out)


# ------------------------------------------------------------ template

# The commented-out examples `tjs init` writes, one group after the
# other (format_map files each under its keyword's group).
_INIT_EXAMPLES = (
    "# GLOBAL ABCX-B.US ABCX.B.US",
    "# GLOBAL ZZC2 ZZC",
    "# TOBASE XYZQ.US XYZQ.TO",
    "# TOBASE ABCX.U.TO ABCX.TO",
    "# DISTINCT WXYQ.US WXYQ.TO",
    "# DELETE ZZZQ.US",
    "# QUOTE XYZQ.TO XYZQ.V",
    "# EXTRACT Example US Dollar Unit Fund | USD | ABCX.U.TO",
    "# CRYPTO ABC ABC12345",
    "# T1135 XYZQ.US CA",
    "# SIMILAR XYZQ.US ABCX.TO",
    "# STABLE ZZUSD USD",
    "# SPLITSHARE ZZQ",
    "# MULT ZZQ1 50",
)


def init_template() -> str:
    """The ticker.map `tjs init` writes: the formatted layout with a
    commented-out example in each group (format_map leaves it as is)."""
    return format_map("\n".join(_INIT_EXAMPLES) + "\n").text
