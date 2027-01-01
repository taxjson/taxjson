"""The rows a run left UNBOOKED that name a symbol of a report (backlog
TJ-6645): `tjs sanity` and `tjs find-missing-history` advised a purchase or an
opening balance for a difference an UNBOOKED row of the account explains. Each
says those rows first (`said`) and holds them in its --json (`documents`).

They are read from the account's report (reports/<account>.sum), whose
DIAGNOSTICS keep every parser's and stage's UNBOOKED lines, a row booked by
hand taken out. A row names its security in words that each parser writes, so
one that only mentions the symbol is named too: the lines say to look at the
row, and leave the advice that follows."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.brokerages.base import (UNBOOKED_PREFIX, row_key_parts,
                                         unbooked_line_key)

# At most this many rows without --details, each cut to a narrow terminal.
_SHOWN = 4
_WIDTH = 100
# (a whole word: the C of "Commission" is no ticker)
_TICKER = re.compile(r"(?<![A-Za-z0-9])[A-Z0-9][A-Z0-9./-]*(?![A-Za-z0-9])")
# A Description a line quotes: its words are not the row's Symbol, but for a
# ticker before a parenthesis ("ZYQ(US0000000001) Tendered to ...", IB).
_QUOTED = re.compile(r"(?<!\w)'[^']*'|\"[^\"]*\"")
_QUOTED_TICKER = re.compile(r"\b([A-Z0-9][A-Z0-9.]*)\(")


@dataclass(frozen=True)
class UnbookedRow:
    """One UNBOOKED line: its account, the row's key (None for a line that
    names no row), what it says, and the report's symbols it names."""
    account: str
    key: Optional[str]
    text: str
    symbols: Tuple[str, ...] = ()


def _tickers(text: str) -> Set[str]:
    """The words of an UNBOOKED line that can be a security's symbol."""
    quoted = {t for q in _QUOTED.findall(text) for t in _QUOTED_TICKER.findall(q)}
    bare = _QUOTED.sub(" ", text).replace("NOT booked", " ")
    return quoted | {t.rstrip("./-") for t in _TICKER.findall(bare)}


def account_rows(root: Path, account: str) -> List[UnbookedRow]:
    """The UNBOOKED lines of the account's last report, each row once."""
    try:
        text = (Path(root) / "reports" / f"{account}.sum").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: Dict[str, UnbookedRow] = {}
    for line in map(str.strip, text.splitlines()):
        if line.startswith(UNBOOKED_PREFIX):
            hit = unbooked_line_key(line)
            said = line[hit[1] if hit else len(UNBOOKED_PREFIX):].lstrip("] ")
            out.setdefault(hit[0] if hit else line,
                           UnbookedRow(account, hit[0] if hit else None, said))
    return list(out.values())


def naming(root: Path, pairs: Iterable[Tuple[str, str]]) -> List[UnbookedRow]:
    """The UNBOOKED rows that name a symbol of `pairs` ((account, symbol as
    the books hold it)) in that account: the symbol, its listing's root (a
    broker writes `ZYQ` for ZYQ.TO), the symbols ticker.map makes it of, and a
    contract's underlying."""
    from taxjson.lib.corp_extract import map_renames, project_corp_map
    from taxjson.lib.cross_listings import listing_root
    from taxjson.lib.option_symbols import is_option_symbol, parse_option_underlying
    wanted: Dict[str, Dict[str, None]] = {}
    for account, symbol in pairs:
        wanted.setdefault(account, {})[symbol] = None
    rows = {a: account_rows(root, a) for a in wanted}
    if not any(rows.values()):
        return []
    path = project_corp_map(Path(root))
    try:
        renames = map_renames(path) if path else {}
    except (OSError, ValueError):
        renames = {}
    out: List[UnbookedRow] = []
    for account, symbols in wanted.items():
        spelled: Dict[str, Set[str]] = {}
        for s in symbols:
            sym = s.upper()
            if is_option_symbol(sym):
                sym = str(parse_option_underlying(sym) or sym).upper()
            names = {sym} | {old.upper() for old, new in renames.items() if new.upper() == sym}
            spelled[s] = names | {listing_root(n) for n in names}
        for r in rows[account]:
            words = _tickers(r.text)
            hit = tuple(s for s in symbols if spelled[s] & words)
            if hit:
                out.append(UnbookedRow(account, r.key, r.text, hit))
    return out


def said(rows: Sequence[UnbookedRow], *, details: bool = False) -> List[str]:
    """The lines a report says before its advice; none for no row."""
    from taxjson.lib.out import act_list, printable, wrap
    if not rows:
        return []
    n = len(rows)
    out = [act_list(f"{n} row{'' if n == 1 else 's'} the run left UNBOOKED: book "
                    f"{'it' if n == 1 else 'them'} before the advice below",
                    list(dict.fromkeys(s for r in rows for s in r.symbols)),
                    "tjs run")]
    for r in rows if details else rows[:_SHOWN]:
        at = row_key_parts(r.key or "")
        line = printable(f"{r.account} {f'{at[0]}:{at[1]} ' if at else ''}{r.text}")
        if details:
            out += wrap(line, None, "  ", "    ")
        else:
            out.append("  " + (line if len(line) <= _WIDTH - 2 else line[:_WIDTH - 5] + "..."))
    if not details and n > _SHOWN:
        out.append(f"  +{n - _SHOWN} more (--details)")
    return out


def documents(rows: Sequence[UnbookedRow]) -> List[Dict[str, Any]]:
    """The rows for --json: {account, row (its key, or null), symbols, text}."""
    return [{"account": r.account, "row": r.key, "symbols": list(r.symbols),
             "text": r.text} for r in rows]
