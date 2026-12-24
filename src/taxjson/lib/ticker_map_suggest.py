"""`tjs ticker-map --suggest [--write]`: every ticker.map line the last
`tjs run` suggested, gathered in one place, each with its reason, and
(with --write) appended to ticker.map.

The run's stages name a ticker.map line wherever the books need the
user's judgment; they are spread over the account messages. Sources, all
in work/ (nothing is recomputed but the cheap reads):

* work/cross_listings.state — the transfer journals between two listings
  that `tjs run` did not join itself (lib/cross_listings: the names
  are missing or disagree, the pairing is ambiguous): `TOBASE FROM TO`
  (never for two companies); and the symbol collisions (one symbol, two
  companies): `EXTRACT words | CURRENCY | SYMBOL` with its `TOBASE`, or
  a template with a placeholder (listed, never written);
* work/xlist_loss_radar.state — a loss on one listing with another
  listing of the same root and an equal name bought within 30 days
  (lib/xlist_loss_radar): `TOBASE FROM TO`, offered (the equal names
  and the trades are the evidence), its reason naming the DISTINCT line
  for two securities;
* work/<account>_symbol_codes.state — Questrade internal codes the run
  could not resolve, with a "looks like" candidate: `GLOBAL CODE TICKER`;
* every stage's .diag — a ticker.map line a message names: IB's "one
  stock under several symbols" (a dated `RENAME OLD NEW YYYY-MM-DD`),
  Questrade's and RBC's "looks renamed" hints (`add to ticker.map:
  GLOBAL OLD NEW`), RBC's US-dollar unit hint (`EXTRACT ...`), the
  crypto price checks' `CRYPTO SYMBOL ID` lines, the gains stage's
  unmapped cross-listing journal (`TOBASE FROM TO`).

* the books' listings (lib/map_hygiene.map_gaps) — a .US and a Canadian
  listing of one root with no ticker.map line for them (MAP-GAP): a pair
  to VERIFY, `TOBASE FROM TO` if one security, `DISTINCT A B` if two
  (`verify`; certainty "verify": `--write` asks which on a terminal,
  `--all` never adds one).

A line the map already has, or one whose symbol the map already renames
(the user's rule wins; an EXTRACT for the same currency and symbol), is
left out; of two EXTRACT lines for one listing the first is offered (the
other is listed as covered by it). A line with a placeholder
(`<number>`, OLD/NEW, `a|b`) is a template, never a suggestion.

A CONDITIONAL hint — the clause that names the line says "if" ("Only if
the position is really held under the other listing …, add to
ticker.map: TOBASE ROOT.US ROOT.TO", "add `GLOBAL A B` … if it is the
same security") — is offered only when the project's books hold every
symbol the line joins (books_symbols: the parsed exports, .tt files and
opening balances, and the holdings files taxjson.toml lists; an option
counts for its underlying). Without that evidence the hint is a guess:
RBC books a dividend on a symbol no file of the account trades under
the payment currency's listing and names the other listing, which for a
US stock does not exist. The run's own message stays; --suggest shows
nothing. An EXTRACT line creates its symbol (its evidence is the row
description the parser read) and a CRYPTO line's id is a Yahoo id: both
are offered as before.
"""
from __future__ import annotations


import json
import os
import re
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from taxjson.project.accounts import accounts_of
from taxjson.lib import project_layout as _PL
from taxjson.lib.clean import PARSE_GROUPS
from taxjson.lib.ticker_map_rules import _TOKEN_RE

# The keywords a suggestion may carry.
KEYWORDS = ("GLOBAL", "TOBASE", "JOURNAL", "DISTINCT", "RENAME", "CRYPTO",
            "EXTRACT")
_RENAMES = ("GLOBAL", "TOBASE", "JOURNAL", "RENAME")
_KW = "|".join(KEYWORDS)
_TICK_RE = re.compile(rf"`((?:{_KW}) [^`]+)`")
_ADD_RE = re.compile(rf"add to ticker\.map:\s+((?:{_KW})\s+\S+\s+\S+)")
# A look-alike ticker change's .tt line (Questrade, RBC: "add to a .tt
# file of this account:  RENAME <date> OLD NEW").
_ADD_TT_RE = re.compile(r"add to a \.tt file[^:]*:\s+(RENAME\s+\d{4}-\d{2}-\d{2}"
                        r"\s+\S+\s+\S+)")
_BARE_RE = re.compile(rf"^\s+((?:{_KW})\s+\S+\s+\S+)\s*$")
# `EXTRACT description words | CURRENCY | SYMBOL` (its words hold
# spaces: read on its own; a backticked one ends at the backtick).
_EXTRACT_RE = re.compile(r"\bEXTRACT\s+([^|`\n]+?)\s*\|\s*([A-Za-z*]{1,5})"
                         r"\s*\|\s*([^\s`|]+)")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# A message that says a change was BOOKED (IB's contract id under two
# symbols): its backticked lines are the way out (DISTINCT, late=
# separate), never suggestions.
_BOOKED_RE = re.compile(r"booked as a ticker change", re.IGNORECASE)
_PLACEHOLDERS = frozenset("""
FROM TO OLD NEW SYMBOL SYM ROOT CODE A B X Y N YAHOO_ID YAHOO_SYMBOL
TICKER CUR YYYY-MM-DD COIN LISTING
""".split())
# A quoted span (a broker's description or file name, as Python's repr
# writes it: '...' or "..."): text from an export, never a message's own
# suggestion — a description "QZ `GLOBAL A B` CO" must not become a map
# line. A quote opens after a non-word character (a possessive's
# apostrophe never opens one).
_QUOTED_RE = re.compile(r"""(?<![A-Za-z0-9])(?:'(?:[^'\\\n]|\\.)*'"""
                        r"""|"(?:[^"\\\n]|\\.)*")(?![A-Za-z0-9])""")
_HEAD_RE = re.compile(r"^(?:[\w.-]+: )?(?:warning|note|error): "
                      r"(?:ATTENTION: |UNBOOKED: )?(?:NOTE: )?")


@dataclass
class Suggestion:
    line: str           # the ticker.map line, e.g. "TOBASE ABC.US ABC.TO"
    reason: str         # one sentence: where it comes from, and why
    source: str         # the work/ file it was read from
    # A line with a placeholder the user must edit (an EXTRACT whose
    # listing or words could not be derived): listed, never written.
    template: bool = False
    # The hint says "if …": offered only when the books hold every
    # symbol the line joins (`needs`; pending).
    conditional: bool = False
    # "evidence": the run's evidence names the line (`--write --all` may
    # add it); "verify": a listing pair the map does not answer
    # (MAP-GAP, lib/map_hygiene) — the user picks `line` (TOBASE) or
    # `alternative` (DISTINCT), never added without asking.
    certainty: str = "evidence"
    kind: str = "line"
    alternative: str = ""

    @property
    def keyword(self) -> str:
        return self.line.split()[0]

    @property
    def tt(self) -> bool:
        """A dated event's .tt line (`RENAME <date> OLD NEW`, date first:
        lib/dated_events), not a ticker.map line: listed, never written
        to ticker.map."""
        parts = self.line.split()
        return (parts[0] == "RENAME" and len(parts) >= 4
                and bool(_DATE_RE.match(parts[1])))

    @property
    def symbols(self) -> List[str]:
        if self.keyword == "EXTRACT":
            return [self.line.rsplit("|", 1)[1].strip()]
        if self.tt:
            return self.line.split()[2:4]
        return self.line.split()[1:]

    @property
    def needs(self) -> List[str]:
        """The symbols of the books a conditional line joins (none for
        an EXTRACT, which creates its symbol, or a CRYPTO id)."""
        if self.keyword in ("EXTRACT", "CRYPTO"):
            return []
        return [x.upper() for x in self.symbols[:2]]

    @property
    def extract_key(self) -> Tuple[str, str]:
        """(CURRENCY, SYMBOL) of an EXTRACT line."""
        parts = [p.strip() for p in self.line.split("|")]
        return parts[1].upper(), parts[2].upper()

    def record(self) -> Dict[str, Any]:
        # kind/certainty: a line the run's evidence names ("line",
        # "evidence": `--write --all` may add it), as against a listing
        # pair to verify ("map-gap", "verify": asked, never added by
        # --all) or a rule no symbol reaches (lib/map_hygiene).
        out = {"line": self.line, "reason": self.reason,
               "source": self.source, "kind": self.kind,
               "certainty": self.certainty}
        if self.alternative:
            out["alternative"] = self.alternative
        if self.template:
            out["template"] = True
        if self.tt:
            out["tt"] = True
        return out


def clean_extract(words: str, cur: str, sym: str) -> Optional[str]:
    """`EXTRACT words | CUR | SYM` as a ticker.map line (the parser's
    rule: lib/ticker_map.parse_side_line), or None for a template or a
    line the map would refuse."""
    from taxjson.lib.ticker_map import parse_side_line
    words = " ".join(str(words or "").split())
    line = f"EXTRACT {words} | {str(cur or '').upper()} | {sym}"
    if (not words or any(c in line for c in "<>…#`")
            or str(sym).upper() in _PLACEHOLDERS
            or not _TOKEN_RE.match(str(sym or ""))):
        return None
    try:
        parse_side_line("EXTRACT", line)
    except ValueError:
        return None
    return line


def _clean(line: str) -> Optional[str]:
    """The candidate as a ticker.map line, or None for a template."""
    parts = line.split()
    if len(parts) < 3:
        return None
    kw = parts[0].upper()
    if kw == "EXTRACT":
        m = _EXTRACT_RE.match(line.strip())
        return clean_extract(*m.groups()) if m else None
    if kw not in KEYWORDS:
        return None
    args = parts[1:]
    if kw == "RENAME":
        if len(args) not in (2, 3, 4):
            return None
    elif len(args) != 2:
        return None
    for a in args:
        if (not _TOKEN_RE.match(a) or a.upper() in _PLACEHOLDERS
                or any(c in a for c in "<>|…")):
            return None
    if kw == "RENAME" and _DATE_RE.match(args[0]):
        # The .tt form (date first, lib/dated_events).
        if len(args) < 3 or args[1].upper() == args[2].upper():
            return None
        return " ".join([kw, args[0], args[1].upper(), args[2].upper()]
                        + args[3:])
    syms = [a.upper() for a in args[:2]]
    if kw != "CRYPTO" and syms[0] == syms[1]:
        return None
    rest = args[2:]
    return " ".join([kw] + syms + rest)


def _headline(text: str, limit: int = 160) -> str:
    """A message's first clause, without its marker."""
    t = _HEAD_RE.sub("", text.strip(), count=1)
    for brk in (" — ", ". ", "; "):
        i = t.find(brk, 20)
        if 0 < i < limit:
            t = t[:i]
            break
    t = " ".join(t.split())
    return t if len(t) <= limit else t[:limit - 1].rstrip() + "…"


# Where a message's clause ends: a sentence ("… listing. Only if …",
# not "e.g. `GLOBAL …`"), a semicolon or a dash.
_BREAK_RE = re.compile(r"(?<!\be\.g)(?<!\bi\.e)\.\s+(?=[A-Z])|;\s|\s—\s")
_IF_RE = re.compile(r"\bif\b", re.I)


def _conditional(text: str, start: int, end: int) -> bool:
    """True when the clause of `text` holding text[start:end] (the
    suggested line) puts it under a condition: "Only if …, add …",
    "add … if it is the same security"."""
    if start < 0:
        return bool(_IF_RE.search(text))
    begin = 0
    for m in _BREAK_RE.finditer(text, 0, start):
        begin = m.end()
    m = _BREAK_RE.search(text, end)
    stop = m.start() if m else len(text)
    return bool(_IF_RE.search(text[begin:start] + " " + text[end:stop]))


def _messages(text: str) -> Iterable[Tuple[str, List[str]]]:
    """(marker line, continuation lines) of a captured .diag."""
    head: Optional[str] = None
    cont: List[str] = []
    for ln in text.splitlines():
        if ln[:1] in (" ", "\t") and head is not None:
            cont.append(ln)
            continue
        if head is not None:
            yield head, cont
        head, cont = ln, []
    if head is not None:
        yield head, cont


def _unquoted(text: str) -> str:
    """`text` without its quoted spans (_QUOTED_RE)."""
    return _QUOTED_RE.sub(" ", text)


def from_diag(path: Path, rel: str) -> List[Suggestion]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: List[Suggestion] = []
    for head, cont in _messages(text):
        whole = _unquoted(" ".join([head] + [c.strip() for c in cont]))
        if _BOOKED_RE.search(whole):
            continue
        # (candidate, its span in `whole`: the clause around it says
        # whether the hint is conditional)
        found = [(m.group(1), m.start(), m.end())
                 for m in _TICK_RE.finditer(whole)
                 if not m.group(1).startswith("EXTRACT")]
        found += [(m.group(1), m.start(), m.end())
                  for m in _ADD_RE.finditer(whole)]
        found += [(m.group(1), m.start(), m.end())
                  for m in _ADD_TT_RE.finditer(whole)]
        found += [(m.group(0), m.start(), m.end())
                  for m in _EXTRACT_RE.finditer(whole)]
        for c in cont:
            m = _BARE_RE.match(_unquoted(c))
            if m:
                i = whole.find(m.group(1))
                found.append((m.group(1), i, i + len(m.group(1))))
        for f, a, b in found:
            line = _clean(f)
            if line:
                out.append(Suggestion(line, _headline(head), rel,
                                      conditional=_conditional(whole, a, b)))
    return out


def from_cross_listings(cache: Path) -> List[Suggestion]:
    from taxjson.lib import cross_listings as XL
    out = []
    state = XL.read_state(cache / XL.STATE)
    for c in state.get("collisions") or []:
        names = " vs ".join(repr(str(n)) for n in (c.get("names") or []))
        why = (f"{c.get('symbol')} names two securities ({names}): the "
               f"rows of {str(c.get('odd') or '')!r} get their own symbol")
        ext = str(c.get("extract") or "")
        m = _EXTRACT_RE.match(ext)
        line = clean_extract(*m.groups()) if m else None
        if line and not c.get("template"):
            out.append(Suggestion(line, why, f"work/{XL.STATE}"))
        elif ext.startswith("EXTRACT ") and "\n" not in ext:
            out.append(Suggestion(
                ext, f"{why} — a template: {c.get('why') or 'edit it'}, "
                f"then add it by hand", f"work/{XL.STATE}", template=True))
        jl = _clean(str(c.get("journal") or ""))
        if jl:
            out.append(Suggestion(
                jl, f"{why}; its transfer journal pairs the separated "
                f"rows with this listing", f"work/{XL.STATE}"))
    for r in state.get("suggested") or []:
        o, i = r.get("out") or {}, r.get("in") or {}
        line = _clean(f"TOBASE {r.get('from')} {r.get('to')}")
        if not line:
            continue
        where = (o.get("account") if o.get("account") == i.get("account")
                 else f"{o.get('account')} -> {i.get('account')}")
        out.append(Suggestion(
            line,
            f"{where}: transfer journal {o.get('symbol')} out "
            f"{float(o.get('quantity') or 0):g} ({o.get('date')}), "
            f"{i.get('symbol')} in ({i.get('date')}); not joined "
            f"automatically: {r.get('reason') or 'unconfirmed'} — add it "
            f"only if they are one security",
            f"work/{XL.STATE}", conditional=True))
    return out


def from_symbol_codes(cache: Path) -> List[Suggestion]:
    from taxjson.lib.symbol_codes import SUFFIX
    out = []
    for p in sorted(cache.glob(f"*{SUFFIX}")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(doc, dict):
            continue
        acct = str(doc.get("account") or p.name[:-len(SUFFIX)])
        for code, info in sorted((doc.get("unresolved") or {}).items()):
            if not isinstance(info, dict):
                continue
            detail = _unquoted(str(info.get("detail") or ""))
            for m in _TICK_RE.finditer(detail):
                line = _clean(m.group(1))
                if line:
                    out.append(Suggestion(
                        line, f"{acct}: Questrade code {code} "
                        f"{_headline(detail.split(' — add ')[0], 200)}",
                        f"work/{p.name}",
                        conditional=_conditional(detail, m.start(),
                                                 m.end())))
    return out


def from_listing_suffix(cache: Path) -> List[Suggestion]:
    """The explicit lines of the listings `tjs run` read from the
    evidence, not the row currency (lib/listing_suffix)."""
    from taxjson.lib import listing_suffix as LS
    out = []
    for line, reason, cond in LS.suggestions(cache):
        ln = _clean(line)
        if ln:
            out.append(Suggestion(ln, reason, f"work/*{LS.SUFFIX}",
                                  conditional=cond))
    return out


def from_xlist_loss_radar(cache: Path) -> List[Suggestion]:
    """The TOBASE line of each loss on one listing with the other
    listing (same root, an equal name) bought in the loss window
    (lib/xlist_loss_radar). Offered, not conditional: the books hold
    both symbols and the equal names are the evidence; DISTINCT is the
    answer when they are two securities (the reason says so)."""
    from taxjson.lib import xlist_state as XST
    try:
        doc = json.loads((cache / XST.STATE).read_text(encoding="utf-8"))
        country = str(doc.get("country") or "")
    except (OSError, ValueError, RecursionError, AttributeError):
        return []
    out = []
    for f in XST.read_state(cache):
        line = _clean(str(f.get("tobase") or ""))
        if line:
            out.append(Suggestion(line, XST.suggestion_reason(f, country),
                                  f"work/{XST.STATE}"))
    return out


def gather(root: Path) -> List[Suggestion]:
    """Every suggestion in the project's work/ (deduplicated by line, the
    first source's reason kept), in a stable order."""
    cache = Path(root) / "work"
    found: List[Suggestion] = []
    if cache.is_dir():
        found += from_xlist_loss_radar(cache)
        found += from_cross_listings(cache)
        found += from_symbol_codes(cache)
        found += from_listing_suffix(cache)
        for p in sorted(cache.glob("*.diag")):
            found += from_diag(p, f"work/{p.name}")
    out: List[Suggestion] = []
    seen: Set[str] = set()
    for s in found:
        if s.line in seen:
            continue
        seen.add(s.line)
        out.append(s)
    return out


def _export_names(root: Path) -> Dict[str, Set[Tuple[str, ...]]]:
    """{listing: its security names} from the parsed exports of every
    taxjson.toml account (cross_listings.gather)."""
    from taxjson.lib import cross_listings as XL
    try:
        cfg = _PL.read_config_soft(root)
    except (OSError, ValueError, UnicodeDecodeError):
        cfg = {}
    accts = cfg.get("accounts") if isinstance(cfg, dict) else None
    _legs, names, _shown = XL.gather(
        root / "work", [str(a) for a in accts] if isinstance(accts, dict)
        else [])
    return names


def _holdings_files(root: Path) -> List[Path]:
    """The holdings files taxjson.toml's accounts list (`holdings`,
    relative to the project), and the positions snapshots in the year's
    holdings/ folder (lib/holdings_dir)."""
    if not _PL.has_config(root):
        return []
    try:
        cfg = _PL.read_config_soft(root)
    except (OSError, ValueError, UnicodeDecodeError):
        return []
    out: List[Path] = []
    for acfg in accounts_of(cfg if isinstance(cfg, dict) else None).values():
        for x in acfg.holdings_paths or []:
            pp = Path(str(x)).expanduser()
            pp = pp if pp.is_absolute() else root / pp
            if pp.is_file():
                out.append(pp)
    from taxjson.lib.holdings_dir import year_files
    out += [q for q in year_files(root)[0] if q not in out]
    return out


# What follows `<account>_` in the name of an account's source book in
# work/, as the run writes it (lib/clean GROUP_BOOKS and GROUP_WORK's
# transfer evidence; the names pipeline/stages' sweep keeps): an export
# group's parse, its corporate-action rows and its transfer evidence, the
# group a parser's id (lib/clean PARSE_GROUPS) or a generic mapping's
# `generic-<name>` (lib/brokerages/generic `_BROKER_NAME_RE`), and the .tt
# journal's transfers (lib/dated_events). A .tt file's conversion,
# `tt_<stem>`, is named by the account's .tt files (`_tt_stems`).
_GROUP_BOOK_RE = re.compile(
    r"(?:" + "|".join(sorted(PARSE_GROUPS))
    + r"|generic-[a-z0-9][a-z0-9_-]{0,39})(?:_corp|_transfers)?"
    r"|tt-journal_transfers")


def _tt_stems(root: Path, name: str) -> Set[str]:
    """The stems of the .tt files `tjs run` reads for the account `name`
    (pipeline/stages `_account_tt_files`: inputs/<name>/*.tt in any case,
    never a hidden file, a lock file or a redacted copy beside the
    exports; with shared exports the crypto_sends.tt generated in work/).
    Their conversions are work/<name>_tt_<stem>.json (lib/pipeline
    `tt_json_path`)."""
    from taxjson.lib import crypto_sends as CS
    try:
        kids = list((_PL.inputs_dir(root) / name).iterdir())
    except OSError:
        kids = []
    stems = {p.stem for p in kids if p.suffix.lower() == ".tt"
             and not p.name.startswith((".", "~$"))
             and not _PL.redacted_copy_beside_exports(p)}
    if CS.tt_path(root, name).is_file():
        stems.add(Path(CS.TT_NAME).stem)
    return stems


def book_source_files(root: Path) -> List[Path]:
    """The work/ files books_symbols reads: each taxjson.toml account's
    source books, by the names the run writes them under: its export
    groups' parses, corporate-action rows and transfer evidence
    (`<account>_<group>.json`, `_corp`, `_transfers`: _GROUP_BOOK_RE), its
    .tt files' conversions (`<account>_tt_<stem>.json` for a .tt it still
    reads: _tt_stems) and its .tt journal's transfers. Nothing else in
    work/ is evidence: a derived book (it carries the map's renames), the
    file of an account the project no longer configures (removed or
    renamed, `rrsp_spousal_ib.json` beside a configured rrsp too), a copy
    (`margin_ib.json.bak.json`, `margin_old_questrade.json`), a dot-file,
    the conversion of a .tt that is gone: each turned a conditional hint
    into an offered TOBASE line (backlog TJ-5039). No readable
    taxjson.toml: no account, none."""
    cache = Path(root) / "work"
    try:
        cfg = _PL.read_config_soft(root) if _PL.has_config(root) else None
        found = sorted(p.name for p in cache.iterdir())
    except (OSError, ValueError, UnicodeDecodeError):
        return []
    out: Set[Path] = set()
    for name in accounts_of(cfg if isinstance(cfg, dict) else None):
        tts = _tt_stems(Path(root), name)
        for n in found:
            rest = (n[len(name) + 1:-len(".json")] if n.startswith(f"{name}_")
                    and n.endswith(".json") else "")
            if rest and (_GROUP_BOOK_RE.fullmatch(rest) or (
                    rest.startswith("tt_") and rest[3:] in tts)):
                out.add(cache / n)
    return sorted(out)


def books_symbols(root: Path, unread: Optional[List[str]] = None) -> Set[str]:
    """Every symbol the project's books name before ticker.map renames
    them — the evidence a conditional hint needs: the configured
    accounts' parsed exports and transfer sidecars, corporate-action
    rows and .tt files (OPENING balances too) in work/ (book_source_files;
    never a derived book: those carry the map's renames), plus the
    holdings files (_holdings_files). An option adds its underlying
    listing. `unread`, when given, gets each source book it could not read
    (its path from the project, `work/...`): the symbols are then short of
    its, which a caller says (`tjs update-tobase-map`'s `books_unread`,
    backlog TJ-5875)."""
    from taxjson.lib.option_symbols import parse_option_underlying
    syms: Set[str] = set()
    for p in book_source_files(root):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            if unread is not None:
                unread.append(Path(os.path.relpath(p, Path(root))).as_posix())
            continue
        rows = doc.get("transactions") if isinstance(doc, dict) else None
        for t in rows if isinstance(rows, list) else []:
            if isinstance(t, dict):
                syms.update(str(t.get(k) or "").upper()
                            for k in ("symbol", "symbol_new"))
    from taxjson.lib.positions_reports import (PositionsReportError,
                                               read_positions)
    for p in _holdings_files(Path(root)):
        try:
            syms.update(str(r.symbol).upper()
                        for r in read_positions(p).rows)
        except (PositionsReportError, OSError, ValueError):
            continue
    syms.discard("")
    for s in list(syms):
        und = parse_option_underlying(s)
        if und:
            syms.add(str(und).upper())
    return syms


@dataclass
class MapState:
    renamed: Dict[str, str]         # FROM -> target, every rename rule
    named: Set[str]                 # every symbol a rule names
    distinct: Set[frozenset]
    crypto: Set[str]
    extract: List[Tuple[str, str, str]]  # (words lower, CUR, SYMBOL)
    lines: Set[str]                 # the map's rule lines, normalised
    dated: Set[frozenset] = frozenset()   # the dated RENAME pairs


def map_state(path: Path) -> MapState:
    if not Path(path).is_file():
        from taxjson.lib.dated_events import tt_renames
        return MapState({}, set(), set(), set(), [], set(),
                        {frozenset((dr.old.upper(), dr.new.upper()))
                         for dr in tt_renames(Path(path).parent)})
    from taxjson.lib.ticker_map_rules import named_symbols
    from taxjson.lib.map_file import parse_map_file
    from taxjson.lib.ticker_map import read_side_rules
    tm = parse_map_file(Path(path))[0]
    renamed: Dict[str, str] = {}
    for d in (tm.glob, tm.tobase, tm.journal):
        renamed.update({k.upper(): v.upper() for k, v in d.items()})
    side = read_side_rules(Path(path))
    lines = set()
    from taxjson.lib.cli_diag import read_text_utf8
    for raw in read_text_utf8(Path(path)).splitlines():
        ln = " ".join(raw.split("#", 1)[0].split()).upper()
        if ln:
            lines.add(ln)
    # The ticker changes the project's .tt files declare count as
    # answered too (lib/dated_events).
    from taxjson.lib.dated_events import tt_renames
    _tt = tt_renames(Path(path).parent)
    return MapState(renamed, set(named_symbols(tm)),
                    {frozenset(p) for p in tm.distinct},
                    {str(k).upper() for k in side.crypto},
                    [(d, c, str(v).upper()) for d, c, v in side.extract],
                    lines,
                    {frozenset((dr.old.upper(), dr.new.upper()))
                     for dr in list(tm.dated) + list(_tt)})


def already(s: Suggestion, st: MapState) -> Optional[str]:
    """Why the map already answers `s` (None: it does not)."""
    if s.line.upper() in st.lines:
        return "already in ticker.map"
    kw, syms = s.keyword, s.symbols
    if kw == "EXTRACT":
        cur, _sym = s.extract_key
        words = s.line.split("|")[0][len("EXTRACT"):].strip().lower()
        from taxjson.lib.brokerages.base import extract_words_match
        for d, c, _v in st.extract:
            # Answered when the map's words are in the suggested ones:
            # every row the suggestion moves, the map's line moves too.
            # A line for the same symbol with other words is not: one
            # that names a transfer's wording leaves the fund's sale
            # where it was (backlog TJ-0438).
            if c in (cur, "*") and extract_words_match(d, words):
                return "ticker.map has an EXTRACT line for it"
        return None
    if kw == "CRYPTO":
        return ("ticker.map has a CRYPTO line for it"
                if syms[0] in st.crypto else None)
    a, b = syms[0], syms[1]
    if frozenset((a, b)) in st.distinct:
        return "ticker.map keeps the two apart (DISTINCT)"
    if kw == "DISTINCT":
        return None
    if frozenset((a, b)) in st.dated:
        return "ticker.map already renames the two (a dated RENAME)"
    if a in st.renamed:
        return f"ticker.map already maps {a}"

    def _end(x):
        seen = set()
        while x in st.renamed and x not in seen:
            seen.add(x)
            x = st.renamed[x]
        return x
    if _end(a) == _end(b):
        return "ticker.map already joins the two"
    return None


# The start of the reason a suggestion is left out for another one
# (covered_by_suggestion), never for the map.
_COVERED = "another suggestion "


def covered_by_suggestion(why: str) -> bool:
    """True when `why` (pending's reason) names another suggestion, not
    a ticker.map rule."""
    return why.startswith(_COVERED)


def pending(root: Path) -> Tuple[List[Suggestion], List[Tuple[Suggestion, str]]]:
    """(the suggestions to offer, [(a suggestion left out, why)]). A
    conditional suggestion whose symbols the books do not all hold is
    in neither list (books_symbols), and neither is a conditional join
    of two listings the exports show apart (cross_listings.shown_apart:
    a CDR — the exports' names or venue, or the interlisted master in a
    Canadian project —, another company): holding both is no evidence
    they are one."""
    st = map_state(_PL.ticker_map_path(Path(root)))
    offer: List[Suggestion] = []
    skipped: List[Tuple[Suggestion, str]] = []
    froms: Dict[str, str] = {}
    extracts: Dict[Tuple[str, str], str] = {}
    books: Optional[Set[str]] = None
    names: Optional[Dict[str, Set[Tuple[str, ...]]]] = None
    receipts: Optional[Dict[frozenset, str]] = None
    for s in gather(root):
        why = already(s, st)
        if why:
            skipped.append((s, why))
            continue
        if s.conditional and s.needs:
            if books is None:
                books = books_symbols(Path(root))
            if not all(x in books for x in s.needs):
                continue
            if s.keyword in ("GLOBAL", "TOBASE") and len(s.needs) == 2:
                if names is None:
                    names = _export_names(Path(root))
                from taxjson.lib.cross_listings import shown_apart
                if receipts is None:
                    from taxjson.lib.tobase_map import receipt_pairs_for
                    receipts = receipt_pairs_for(Path(root))
                if shown_apart(s.needs[0], s.needs[1], names, receipts):
                    continue
        if s.keyword == "EXTRACT":
            prev = extracts.get(s.extract_key)
            if prev is not None:
                skipped.append((s, f"{_COVERED}moves those rows "
                                   f"({prev})"))
                continue
            extracts[s.extract_key] = s.line
        if s.keyword in _RENAMES and not s.tt:
            prev = froms.get(s.symbols[0])
            if prev is not None:
                skipped.append((s, f"{_COVERED}maps "
                                   f"{s.symbols[0]} ({prev})"))
                continue
            froms[s.symbols[0]] = s.line
        offer.append(s)
    return offer, skipped


def verify(root: Path, offer: Iterable[Suggestion] = ()
           ) -> Tuple[List[Suggestion], List[str]]:
    """(the listing pairs to verify — MAP-GAP, lib/map_hygiene.map_gaps
    — as "verify" suggestions, the files that could not be read). A pair
    an offered suggestion already joins or parts (`offer`: the cross-
    listing loss radar's TOBASE line, a transfer journal's) is left to
    that one; a pair the map answers is left out (already)."""
    from taxjson.lib import map_hygiene as MH
    gaps, unread = MH.map_gaps(Path(root))
    named = {frozenset(x.upper() for x in s.symbols[:2]) for s in offer
             if s.keyword in ("TOBASE", "GLOBAL", "JOURNAL", "DISTINCT")}
    st: Optional[MapState] = None
    out: List[Suggestion] = []
    for g in gaps:
        if frozenset((g.us, g.ca)) in named:
            continue
        s = Suggestion(g.tobase, g.reason,
                       "reports/*_holdings.toml, work/*_raw.json",
                       certainty="verify", kind="map-gap",
                       alternative=g.distinct)
        if st is None:
            st = map_state(_PL.ticker_map_path(Path(root)))
        if already(s, st):
            continue
        out.append(s)
    return out, unread


def comment(s: Suggestion, today: Optional[str] = None) -> str:
    """The comment written after an appended line: the date and reason,
    on one line."""
    day = today or _date.today().isoformat()
    why = " ".join(s.reason.replace("#", "").split())
    return f"tjs ticker-map --suggest {day}: {why}"


def appended_text(current: str, chosen: Iterable[Suggestion],
                  today: Optional[str] = None) -> str:
    """ticker.map's text with the chosen lines appended (one comment
    line above each)."""
    chosen = list(chosen)
    if not chosen:
        return current
    out = current
    if out and not out.endswith("\n"):
        out += "\n"
    if out.strip():
        out += "\n"
    for s in chosen:
        out += f"# {comment(s, today)}\n{s.line}\n"
    return out
