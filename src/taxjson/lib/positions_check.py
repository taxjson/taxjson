"""What `tjs sanity` checks beyond the quantity table: the books'
COST against a positions report's, the books' positions on a past date,
and income paid on a share count the books do not hold.

Costs (`compare_costs`): a broker's book value is not the books' ACB and
is not meant to be. The difference is reported with a REASON, never as
a failure (sanity's exit code stays the quantity check's):

  Canada (the books' ACB is the s.47 average over all your taxable
  accounts, CA-ACB-01, with denied superficial losses added, s.53(1)(f)):
    superficial-loss  the books' ACB carries denied superficial losses;
                      a broker's book value does not
    pooled            the same shares in another of your taxable
                      accounts: the books average them (s.47), the
                      broker shows this account's own cost
    return-of-capital the books lowered the ACB for a return of capital
                      the broker may not have applied (or the reverse)
    spin-off          a spin-off's election moved part of the parent's
                      ACB to the new shares (s.86.1); the broker may
                      split it differently, or not at all
    broker-fx         the broker's book value in Canadian dollars for a
                      foreign listing, converted at its own rates; the
                      books convert each purchase at the Bank of Canada
                      rate of its day
    lot-basis         the broker's cost is its LOT basis (sales matched
                      to lots); Canadian ACB is the average cost
  United States (the books' basis is FIFO lots per account with
  §1091(d) additions):
    wash-sale         wash-sale basis additions — a broker shows them
                      only for washes inside the same account
    lot-method        the broker may match sales to lots by another
                      method than FIFO (specific identification)
    return-of-capital as above
    spin-off          as above (§355)
  Both: unexplained — none of those closes the gap: a missing or
  mis-costed purchase, an opening line's cost, or the broker's error.

A cost in the project's base currency is compared with the filing books
(work/<acct>_gains_wash.json, else _gains.json); a cost in the
position's own foreign currency with the account's native-currency
books (work/<acct>_raw_gains.json: no superficial-loss additions, no
pooling — said in the row).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# Rows that move a position (quantity); SPLIT scales or renames it.
_QTY_ACTIONS = ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE')
# Rows that change a position or its cost after a date.
_COST_ACTIONS = _QTY_ACTIONS + ('SPLIT', 'ADJUST', 'DISALLOW')

# The share count a dividend row's description states ("... ON 500
# SHS", "ON 40 SHRS") — the parsers' own pattern (parsers/toolbox/
# descriptions, which brokerages.base re-exports: lib reads no toolbox).
from taxjson.lib.brokerages.base import _DIV_QTY_ON_SHS_RE  # noqa: E402


class BaseBookError(ValueError):
    """An account's merged books (work/<acct>_base.json) exist but
    cannot be read: the message names the file and why."""


def unchecked_line(names: List[str], tail: str = "") -> str:
    """`tjs sanity`'s UNCHECKED line (pipeline/sanity): `names`, the
    accounts with positions no holdings file was compared with, then
    `tail`. The checklist's sanity step shows it, built from `sanity
    --json` (lib/checklist `_sanity_verdict`: TJ-5676)."""
    return (f"UNCHECKED: {len(names)} account(s) with positions and no holdings "
            f"file: " + ", ".join(names[:3])
            + (f" +{len(names) - 3} more" if len(names) > 3 else "") + tail)


def incomplete_line(notes: int, accounts: int, unread: int, holdings: str) -> str:
    """`tjs sanity`'s INCOMPLETE line: `notes` notes leave something
    unchecked, `accounts` of them an account's `holdings` in taxjson.toml,
    `unread` a file in the holdings folder (`holdings`, as shown) that is
    not read, the rest snapshots there not compared. Its --json's
    `incomplete` carries the three counts, from which the checklist's
    sanity step shows it (TJ-5676)."""
    snaps = notes - accounts - unread
    return ("INCOMPLETE: " + "; ".join(
        ([f"{accounts} account(s) with `holdings` in taxjson.toml not checked"]
         if accounts else [])
        + ([f"{snaps} snapshot(s) in {holdings}/ not compared"] if snaps > 0 else [])
        + ([f"{unread} file(s) in {holdings}/ not read"] if unread else []))
        + " (the notes on stderr): fix "
        + ("them" if snaps > 0 or unread else "the paths") + ", then re-run")


def load_base_rows(cache: Path, account: str, *,
                   strict: bool = False) -> List[Dict[str, Any]]:
    """The account's merged books (work/<acct>_base.json) rows, [] when
    missing or unreadable. `strict`: a file that is there but cannot be
    read (not JSON, not a books document) raises BaseBookError instead
    — read as an empty history, it made `sanity` compare a dated
    snapshot with the latest books and certify it (audit 2026-10-24
    B18); a missing file is still no history. A books document is the
    object `tjs run` writes, with a `transactions` list: `{}` or a
    bare list is no books either (backlog TJ-0010)."""
    p = Path(cache) / f"{account}_base.json"
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as e:
        if strict:
            raise BaseBookError(f"work/{p.name}: cannot be read "
                                f"({e.strerror or e})") from None
        return []
    try:
        doc = json.loads(text)
    except ValueError as e:
        if strict:
            raise BaseBookError(f"work/{p.name}: not JSON ({e})") from None
        return []
    if strict and not (isinstance(doc, dict)
                       and isinstance(doc.get("transactions"), list)):
        raise BaseBookError(f"work/{p.name}: not a books document "
                            f"(no transactions list)")
    rows = doc.get("transactions") if isinstance(doc, dict) else doc
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        if strict:
            raise BaseBookError(f"work/{p.name}: not a books document "
                                f"(no transactions list)")
        return []
    return [r for r in rows if isinstance(r, dict)]


def pool_splits(pool_rows: Iterable[Dict[str, Any]],
                account: str) -> List[Dict[str, Any]]:
    """The splits (and renames) of a blended pass's merged books
    (`pool_rows`) that only other accounts' books carry, as copies
    booked in `account`. The engines apply a split to the whole
    security, every account's shares (Canada's s.47 pool, the US lots
    alike), but each account's books hold only the splits its own
    exports report: a walk of one account's books left its shares
    unsplit, so its share of a pool was apportioned on the old count and
    `sanity` compared the old count (backlog TJ-0696). An event the
    account reports itself is not added, and an event several other
    accounts report is added once, its earliest copy (of one date, the
    first account's by name, `account_tie`: the copy the engines keep, so
    the walk of an account with no copy reads the settle lag at the kept
    copy's clock time, as the engine does, whatever the order of the
    accounts' tables: backlog TJ-6082). A split that keeps
    its ticker is one event by `_events_lacked` (two splits one account
    reports are two, one split two accounts report at two ratios one:
    backlog TJ-6100). A rename is one event by its symbol and
    new symbol within SPLIT_DATE_WINDOW_DAYS, whatever its ratio (an
    account's own, a merger's per-account one, which the engines fold
    into one event: CA-CORP-13; `_rename_seen`)."""
    from taxjson.lib.corporate_timeline import account_tie
    splits = [r for r in pool_rows if isinstance(r, dict)
              and str(r.get("action") or "").upper() == "SPLIT"]
    own = [r for r in splits if str(r.get("account") or "") == account]
    others = sorted((r for r in splits if str(r.get("account") or "") != account),
                    key=lambda r: (str(r.get("date") or ""), account_tie(r)))
    lacked = _events_lacked(own + others, account)
    renames: Dict[Tuple[str, str], List[Any]] = {}
    for r in own:
        if _kept_ratio(r) is None:
            _rename_seen(r, renames)
    out = []
    for r in others:
        if (id(r) not in lacked if _kept_ratio(r) is not None
                else _rename_seen(r, renames)):
            continue            # the account's own copy, or one added
        out.append(dict(r, account=account,
                        pool_split_of=str(r.get("account") or "")))
    return out


def _kept_ratio(r: Dict[str, Any]) -> Optional[float]:
    """The ratio of a SPLIT row that keeps its ticker; None for a rename
    or a ratio that does not read."""
    from taxjson.lib.corporate_timeline import normalize_symbol_new
    if normalize_symbol_new(str(r.get("symbol") or ""), r.get("symbol_new")):
        return None
    try:
        return float(r.get("quantity") or 0)
    except (TypeError, ValueError):
        return None


def _events_lacked(rows: List[Dict[str, Any]], account: str) -> Set[int]:
    """id() of the copy added for each split event that keeps its ticker
    and that `account` reports no copy of (`rows`: its own splits first,
    then the others' by date; the earliest copy of the others'). Copies
    are one event first by the engines' identity (corporate_timeline
    `split_seen`, engine/splits `_dedupe_corporate_splits`: the same
    symbol and ratio, up to rounding, within SPLIT_DATE_WINDOW_DAYS;
    CA-CORP-12 / US-CORP-13), each joining the first event it repeats.
    Then two events of a symbol within the window that no one account
    reports both of are one event at two ratios, the nearest ratios
    first: each split an account reports covers one other account's
    (a broker derives a ratio from the whole shares it delivered: 1.48
    for a 3-for-2 of 25 shares, 1.5 for one of 10; the engines apply
    both, backlog TJ-6145). Two splits one account reports are two
    events (TJ-6100: a reverse split and a forward split a day apart)."""
    import math
    from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS, split_seen
    events: List[Dict[str, Any]] = []
    for r in rows:
        ratio = _kept_ratio(r)
        if ratio is None:
            continue
        sym, day = str(r.get("symbol") or ""), str(r.get("date") or "")
        ev = next((e for e in events if split_seen(set(e["seen"]), sym, day, ratio, "",
                                                   note=False) is not None), None)
        if ev is None:
            ev = {"seen": set(), "row": r, "sym": sym, "ratio": ratio, "day": _iso_day(r),
                  "accounts": set()}
            split_seen(ev["seen"], sym, day, ratio, "", note=False)
            events.append(ev)
        ev["accounts"].add(str(r.get("account") or ""))
    while True:
        pairs = [(abs(math.log(a["ratio"] / b["ratio"])), i, j)
                 for i, a in enumerate(events) for j, b in enumerate(events)
                 if i < j and a["sym"] == b["sym"] and a["ratio"] > 0 < b["ratio"]
                 and not a["accounts"] & b["accounts"]
                 and (a["day"] is None or b["day"] is None
                      or abs((a["day"] - b["day"]).days) <= SPLIT_DATE_WINDOW_DAYS)]
        if not pairs:
            break
        _dist, i, j = min(pairs)
        events[i]["accounts"] |= events.pop(j)["accounts"]
    return {id(e["row"]) for e in events if account not in e["accounts"]}


def _iso_day(r: Dict[str, Any]) -> Optional[Any]:
    """A row's date as a date; None where it does not read."""
    from datetime import date as _d
    try:
        return _d.fromisoformat(str(r.get("date") or "")[:10])
    except ValueError:
        return None


def _rename_seen(r: Dict[str, Any],
                 renames: Dict[Tuple[str, str], List[Any]]) -> bool:
    """Whether the SPLIT row `r` (a rename, or a row whose ratio does
    not read) is a copy of an event already in `renames`, recording it
    when not (`pool_splits`): by its symbols and date, within
    SPLIT_DATE_WINDOW_DAYS (an unreadable date matches every copy)."""
    from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS,
                                                normalize_symbol_new)
    sym = str(r.get("symbol") or "")
    d = _iso_day(r)
    days = renames.setdefault((sym, normalize_symbol_new(sym, r.get("symbol_new"))), [])
    if any(o is None or d is None or abs((o - d).days) <= SPLIT_DATE_WINDOW_DAYS
           for o in days):
        return True
    days.append(d)
    return False


def without_pool_cut(rows: List[Dict[str, Any]],
                     pool_rows: Optional[List[Dict[str, Any]]],
                     account: str) -> List[Dict[str, Any]]:
    """`account`'s `rows` less those the pass across accounts cut at its
    snapshot (taxjson-merge --opening-cutoff, a rename only another
    account reports): they are not in `pool_rows`, the merged books. A
    view that walks such a row with pool_splits would carry the old
    purchase through that rename beside the snapshot's shares (backlog
    TJ-1168). `rows` as they are without pool rows of the account."""
    kept = {r.get("id") for r in pool_rows or []
            if isinstance(r, dict) and r.get("account") == account}
    if not kept:
        return rows
    return [r for r in rows if r.get("id") in kept or not r.get("id")
            or r.get("account") != account]


# The merged books of the blended passes (pipeline/stages
# stage_blended_wash_pass): the taxable accounts', the crypto accounts'.
BLEND_BASES = (".blend_base.json", ".cryptoblend_base.json")


def blended_pool_rows(cache: Path, account: str) -> List[Dict[str, Any]]:
    """The rows of the blended pass's merged books `account` is in, when
    its filing books (work/<account>_gains_wash.json) are split from
    that pass; [] otherwise (its own pass: its pools are its own)."""
    try:
        doc = json.loads((Path(cache) / f"{account}_gains_wash.json")
                         .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    meta = doc.get("metadata") if isinstance(doc, dict) else None
    if not (isinstance(meta, dict) and meta.get("split_from")):
        return []
    for name in BLEND_BASES:
        try:
            pool = json.loads((Path(cache) / name).read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = pool.get("transactions") if isinstance(pool, dict) else None
        if isinstance(rows, list) and any(
                isinstance(r, dict) and r.get("account") == account
                for r in rows):
            return rows
    return []


# The blended passes' gains documents, beside their merged books
# (BLEND_BASES).
BLEND_GAINS = (".blend_gains_wash.json", ".cryptoblend_gains_wash.json")


def split_dates_of(gains: Path) -> Dict[str, Dict[str, str]]:
    """The `split_dates` the engine wrote for the books of a gains file
    (lib/corporate_timeline `split_dates_key`: {id of a SPLIT copy:
    {"date", "time"}, the moment its event was applied at, another
    account's earlier copy's}, `split_moments`): the file's own, or, for
    an account's filing books split from a blended pass (its metadata's
    `split_from`), that pass's document beside it, the equity blend's or
    the crypto blend's. {} when there is none, or it cannot be read. A
    walk of an account's own rows places each copy so (`at_split_dates`),
    as the engine did (CA-CORP-12 / US-CORP-13; backlog TJ-6029)."""
    from taxjson.lib.corporate_timeline import SPLIT_DATES, split_moments
    gains = Path(gains)
    try:
        doc = json.loads(gains.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    own = split_moments(doc.get(SPLIT_DATES))
    if own:
        return own
    meta = doc.get("metadata")
    if not (isinstance(meta, dict) and meta.get("split_from")):
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for name in BLEND_GAINS:
        try:
            blend = json.loads((gains.parent / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(blend, dict):
            out.update(split_moments(blend.get(SPLIT_DATES)))
    return out


def engine_split_dates(cache: Path, account: str) -> Dict[str, Dict[str, str]]:
    """`split_dates_of` the account's filing books in work/ (`cache`):
    work/<account>_gains_wash.json, else its own pass's _gains.json."""
    for name in (f"{account}_gains_wash.json", f"{account}_gains.json"):
        p = Path(cache) / name
        if p.exists():
            return split_dates_of(p)
    return {}


def dated_between_copies(cache: Path, accounts: Iterable[str],
                         rows: List[Dict[str, Any]], day: str, *,
                         others: Iterable[str] = (),
                         clock: bool = False) -> Dict[str, Dict[str, Any]]:
    """The splits of `rows` (the books of `accounts`, in work/ `cache`)
    the run applied at another account's copy (`split_dates`) on or
    before `day`: {symbol: {"day", "applied": the date applied,
    "applied_at": it, with its clock time where a copy of the accounts
    shares that date (a US project's day), "applied_by": the accounts of
    `others` with a copy on that date, "own": [(the date, or the moment,
    of each of the accounts' copies, account)], "own_qty": the books'
    units on `day` walked on the accounts' own copies, "engine_qty":
    walked as the engine applied it}} for each symbol the two walks hold
    differently on `day`, which they can from the date applied to the
    books' end. A broker statement of that day can show either (`tjs
    sanity` compares it with the own copy: the broker's paper; backlog
    TJ-6029)."""
    from taxjson.lib.corporate_timeline import at_split_dates
    accounts = list(accounts)
    dates: Dict[str, Dict[str, str]] = {}
    for a in accounts:
        dates.update(engine_split_dates(cache, a))
    moved = [r for r in rows if r.get("action") == "SPLIT"
             and str(r.get("id")) in dates and dates[str(r.get("id"))]["date"] <= day]
    if not moved:
        return {}
    own = positions_on(rows, day, clock=clock)
    eng = positions_on(at_split_dates(rows, dates) or [], day, clock=clock)

    def when(d: str, tm: str, timed: bool) -> str:
        return f"{d} {tm or '00:00:00'}" if timed else d
    out: Dict[str, Dict[str, Any]] = {}
    for r in moved:
        sym = str(r.get("symbol") or "")
        at = dates[str(r.get("id"))]
        mine = [t for t in moved if str(t.get("symbol") or "") == sym]
        timed = any(str(t.get("date") or "") == at["date"] for t in mine)
        for s in dict.fromkeys((str(r.get("symbol_new") or "").strip() or sym, sym)):
            if s in out or abs(own.get(s, 0.0) - eng.get(s, 0.0)) <= 1e-9:
                continue
            by = sorted(a for a in others if a not in accounts and any(
                t.get("action") == "SPLIT" and str(t.get("symbol") or "") == sym
                and str(t.get("date") or "") == at["date"]
                for t in load_base_rows(cache, a)))
            out[s] = {"day": day, "applied": at["date"], "applied_at": when(at["date"], at["time"], timed),
                      "applied_by": by,
                      "own": sorted({(when(str(t.get("date") or ""), str(t.get("time") or ""), timed),
                                      str(t.get("account") or "")) for t in mine}),
                      "own_qty": own.get(s, 0.0), "engine_qty": eng.get(s, 0.0)}
    return out


def book_rows(cache: Path, account: str, *,
              strict: bool = False) -> List[Dict[str, Any]]:
    """The rows the account's books hold positions from: its merged rows
    (load_base_rows; `strict` as there) plus the missing-history
    openings its gains run booked (the .tt OPENING cost=unknown
    lines: units bought before the data, which no row of the merged
    books carries — lib/missing_history.openings_from_log). Every view
    of the books' positions on a date reads these, so it holds the
    same units the books do — and the splits another account of its
    blended pool reports (pool_splits: the engines split every
    account's shares; backlog TJ-0696)."""
    from taxjson.lib.missing_history import openings_from_log
    _pool = blended_pool_rows(cache, account)
    rows = without_pool_cut(load_base_rows(cache, account, strict=strict),
                            _pool, account)
    rows = rows + pool_splits(_pool, account)
    for name in (f"{account}_gains.json", f"{account}_gains_wash.json"):
        p = Path(cache) / name
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict):
            return rows + openings_from_log(doc, account)
    return rows


def load_inventory(path: Path) -> Dict[str, Dict[str, Any]]:
    """{symbol: inventory entry} of a gains file (summed per symbol).
    `unknown_cost`: a row of the symbol has no known cost (an OPENING
    cost=unknown line's units): its total_cost is a placeholder, never
    a cost to compare (backlog TJ-0818)."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for h in (doc.get("inventory") or []) if isinstance(doc, dict) else []:
        sym = str(h.get("symbol") or "")
        if not sym:
            continue
        e = out.setdefault(sym, {"qty": 0.0, "total_cost": 0.0,
                                 "deferred_wash": 0.0,
                                 "currency": h.get("currency") or "",
                                 "unknown_cost": False})
        e["unknown_cost"] = e["unknown_cost"] or bool(h.get("unknown_cost"))
        e["qty"] += float(h.get("qty") or 0.0)
        e["total_cost"] += float(h.get("total_cost") or 0.0)
        e["deferred_wash"] += float(h.get("deferred_wash") or 0.0)
    return out


def last_day(rows: Iterable[Dict[str, Any]]) -> str:
    return max((str(r.get("date") or "") for r in rows
                if r.get("action") in _COST_ACTIONS), default="")


def _ordered(rows, *, clock: bool = False):
    """The rows in the books' order, by trade date. At one date an
    opening balance first, then a split — effective at the market's
    open, whatever clock time its row carries — then the day's trades
    by clock time, as the Canada engine and the record-date balance walk
    take them (corporate_timeline 'ca_balance', apply_distributions
    .balance_on): a noon-stamped split no longer scaled a 09:30
    purchase of the same day (backlog TJ-0812). `clock`: the US
    engine's order instead (corporate_timeline 'us_main': clock time
    first, then the rung), which takes a split stamped after a trade
    after it. Rows tied on the key keep their order (stable sort)."""
    def _rung(r):
        a = r.get("action")
        return 0 if a == "OPENING_BALANCE" else 1 if a == "SPLIT" else 2
    if clock:
        return sorted(rows, key=lambda r: (str(r.get("date") or ""),
                                           str(r.get("time") or ""),
                                           _rung(r)))
    return sorted(rows, key=lambda r: (str(r.get("date") or ""), _rung(r),
                                       str(r.get("time") or "")))


class _BookOrder:
    """The books' order (_ordered) of a rows list, sorted once for the
    calls of one check that read the same list unchanged
    (income_share_mismatches asks a position on up to a hundred days of
    one account's rows, twice a day: backlog TJ-4981). By the list
    itself, which it keeps, so another list is sorted on its own."""

    def __init__(self) -> None:
        self._kept: Dict[Tuple[int, bool], Tuple[Any, List[Dict[str, Any]]]] = {}

    def of(self, rows: Any, clock: bool) -> Optional[List[Dict[str, Any]]]:
        """`rows` in the books' order; None for anything but a list
        (the caller sorts it itself)."""
        if type(rows) is not list:
            return None
        hit = self._kept.get((id(rows), clock))
        if hit is None or hit[0] is not rows:
            hit = self._kept[(id(rows), clock)] = (rows, _ordered(rows, clock=clock))
        return hit[1]


def positions_on(rows: Iterable[Dict[str, Any]], day: str, *,
                 settled: bool = False,
                 before: bool = False,
                 clock: bool = False,
                 in_order: Optional[List[Dict[str, Any]]] = None) -> Dict[str, float]:
    """{symbol: quantity} after every row traded on or before `day`
    (`before`: strictly before it; `settled`: by settlement date — the
    holder of record). Splits scale the symbol's shares; a rename moves
    them to the new symbol. One split reported twice (two accounts'
    or two sources' copies, nearby dates) applies once: the position
    is keyed by symbol, so the event is too (split_copies,
    CA-CORP-12). Rows are taken in the books' order (_ordered; `clock`:
    the US engine's; `in_order`: these rows already in that order,
    _BookOrder)."""
    from taxjson.lib.corporate_timeline import split_copies
    rows = list(rows)
    dup = split_copies(rows)
    pos: Dict[str, float] = {}
    for r in (_ordered(rows, clock=clock) if in_order is None else in_order):
        d = str((r.get("date_settle") if settled else None)
                or r.get("date") or "")
        if (d >= day) if before else (d > day):
            continue
        a = r.get("action")
        sym = str(r.get("symbol") or "")
        if a in _QTY_ACTIONS:
            pos[sym] = pos.get(sym, 0.0) + float(r.get("quantity") or 0.0)
        elif a == "SPLIT" and id(r) not in dup:
            new = str(r.get("symbol_new") or "").strip() or sym
            q = pos.pop(sym, 0.0) * float(r.get("quantity") or 0.0)
            pos[new] = pos.get(new, 0.0) + q
    return {s: q for s, q in pos.items() if abs(q) > 1e-9}


def positions_before(rows: Iterable[Dict[str, Any]], row: Dict[str, Any], *,
                     clock: bool = False) -> Dict[str, float]:
    """{symbol: quantity} just before `row` (one of `rows`, by identity)
    in the books' order (_ordered; `clock`: the US engine's, which takes
    a day by the clock, so a split stamped 20:25 comes after that
    morning's trades). The rows after it, `row` itself too, are left out;
    {} when `row` is not among them."""
    order = _ordered(list(rows), clock=clock)
    k = next((i for i, r in enumerate(order) if r is row), None)
    if k is None:
        return {}
    pre = order[:k]
    return positions_on(pre, "9999-12-31", in_order=pre)


def touched_after(rows: Iterable[Dict[str, Any]], day: str) -> Set[str]:
    """Symbols with a position or cost row dated after `day`."""
    out: Set[str] = set()
    for r in rows:
        if r.get("action") in _COST_ACTIONS \
                and str(r.get("date") or "") > day:
            out.add(str(r.get("symbol") or ""))
            if r.get("symbol_new"):
                out.add(str(r["symbol_new"]))
    return out


def roc_symbols(rows: Iterable[Dict[str, Any]]) -> Set[str]:
    """Symbols the books lowered the cost of for a return of capital
    (an ADJUST that is one, income_dating.is_return_of_capital: type
    roc, or a negative amount). A spin-off's parent cost reduction is
    not one (spinoff_symbols; 2026-10-23 audit #11)."""
    from taxjson.characterize.income_dating import is_return_of_capital
    out: Set[str] = set()
    for r in rows:
        if not is_return_of_capital(r):
            continue
        if (str(r.get("type") or "").lower() == "roc"
                or float(r.get("net_amount") or 0.0) < 0):
            out.add(str(r.get("symbol") or ""))
    return out


def spinoff_symbols(rows: Iterable[Dict[str, Any]]) -> Set[str]:
    """Symbols whose cost a spin-off's election moved to the new shares
    (the parent's cost-reduction ADJUST a corporate action books: it
    carries corp_event_id, or the US type spinoff_355) — and the new
    shares themselves: the purchase the same event books (its
    corp_event_id, or spinoff_355), whose cost is the allocation, not a
    purchase the broker may have costed otherwise (backlog TJ-0444:
    "unexplained")."""
    rows = list(rows)
    out: Set[str] = set()
    events: Set[Tuple[str, str]] = set()
    for r in rows:
        if r.get("action") != "ADJUST":
            continue
        if (r.get("corp_event_id")
                or str(r.get("type") or "").lower() == "spinoff_355"):
            out.add(str(r.get("symbol") or ""))
            if r.get("corp_event_id"):
                events.add((str(r.get("account") or ""),
                            str(r.get("corp_event_id"))))
    for r in rows:
        if r.get("action") != "BUYSELL":
            continue
        try:
            if float(r.get("quantity") or 0.0) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        if ((str(r.get("account") or ""), str(r.get("corp_event_id")))
                in events
                or str(r.get("type") or "").lower() == "spinoff_355"):
            out.add(str(r.get("symbol") or ""))
    return out


def fractions_awaiting_cash(rows: Iterable[Dict[str, Any]], day: str
                            ) -> Dict[str, List[Dict[str, Any]]]:
    """{symbol: [{"quantity", "received", "paid"}]}: the fractions of
    spin-offs (an s.86.1 election's, a registered account's: TJ-6482) the books hold at the end of `day` and the broker
    does not — received with the whole shares on the spin-off date and
    sold for their cash in lieu on a later day (lib/corp_actions
    ._allocated_spinoff_selling_fraction, CA-CORP-05). A broker's
    snapshot between the two shows the whole shares only, which is no
    difference to report (backlog TJ-0149). A share-for-share merger's
    fraction likewise: the exchange (a SPLIT row) gives it, and its sale
    for the cash in lieu is dated when the cash is paid (backlog
    TJ-0866); its entries carry "event": "merger"."""
    from taxjson.lib.corp_actions import SHELTERED_DEFAULT
    rows = list(rows)
    got: Dict[str, str] = {}
    merged: Dict[str, str] = {}
    for r in rows:
        eid = str(r.get("corp_event_id") or "")
        if not eid or float(r.get("quantity") or 0.0) <= 0:
            continue
        d = str(r.get("date") or "")[:10]
        if r.get("action") == "BUYSELL":
            got[eid] = min(got.get(eid, d), d)
        elif r.get("action") == "SPLIT":
            merged[eid] = min(merged.get(eid, d), d)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        q = float(r.get("quantity") or 0.0)
        eid = str(r.get("corp_event_id") or "")
        if r.get("action") != "BUYSELL" or not -1.0 < q < 0.0 or not eid:
            continue
        paid = str(r.get("date") or "")[:10]
        if (r.get("corp_election") in ("rollover_s_86_1", SHELTERED_DEFAULT)
                and eid in got):
            rec, extra = got.get(eid, ""), {}
        elif eid in merged and r.get("corp_cash"):
            rec, extra = merged[eid], {"event": "merger"}
        else:
            continue
        if rec and rec <= day < paid:
            out.setdefault(str(r.get("symbol") or ""), []).append(
                {"quantity": -q, "received": rec, "paid": paid, **extra})
    return out


# ------------------------------------------------------------------ income

# The window before a pay date in which the shares a dividend states must
# have been held when the row gives no record or ex-date: the record
# date of a monthly or quarterly payer sits in it (a quarterly payer's
# pay date can trail its record date by several weeks).
INCOME_WINDOW_DAYS = 45


def _record_date_of(r: Dict[str, Any]) -> str:
    """The row's record date: its `record_date` (a parser's, a .tt
    record=), else the one its description prints ("REC 09/26/25")."""
    rec = str(r.get("record_date") or "")
    if rec:
        return rec
    from taxjson.lib.brokerages.base import income_facts_from_description
    try:
        return str(income_facts_from_description(
            str(r.get("description") or "")).get("record_date") or "")
    except Exception:                                   # noqa: BLE001
        return ""


def held_as(rows: Iterable[Dict[str, Any]], sym: str, day: str, *,
            settled: bool = False, before: bool = False,
            clock: bool = False, order: Optional[_BookOrder] = None) -> float:
    """The units the books held on `day` of the security `sym` names
    now: its own position plus the units a later ticker change (a
    rename SPLIT row into `sym` — a broker's corporate action, a dated
    .tt RENAME, a ticker.map rename — dated after `day`) carried in from
    the old symbol, at the change's ratio. A dividend paid under the new
    ticker on a record date before the change was earned on the old
    one's shares.

    The renames are followed by date, in the books' order: each other
    symbol's position on `day` moves with the first rename of that
    symbol after `day`, then with the first rename of where it landed,
    and so on; it counts (at the ratios so far) when that path reaches
    `sym`. A rename of a ticker that had already been renamed away
    (a reused ticker: OLD -> NEW, then a new OLD -> OTHER) carries only
    the shares bought under the reused ticker, never the ones that left
    with the earlier rename (audit finding 61). `clock`: the US
    engine's order of a day's rows (_ordered; backlog TJ-1094). `order`:
    a caller's _BookOrder, when it asks again of the same unchanged
    list."""
    ordered = order.of(rows, clock) if order is not None else None
    rows = list(rows)
    if ordered is None:
        ordered = _ordered(rows, clock=clock)
    pos = positions_on(rows, day, settled=settled, before=before,
                       clock=clock, in_order=ordered)
    # Each held symbol's shares on `day`: where they are now, and the
    # ratio applied on the way.
    lots = {s: (s, 1.0) for s in pos if s != sym}
    total = pos.get(sym, 0.0)
    for r in ordered:
        if not lots:
            break
        if r.get("action") != "SPLIT":
            continue
        new = str(r.get("symbol_new") or "").strip()
        old = str(r.get("symbol") or "")
        if not new or new == old:
            continue
        d = str((r.get("date_settle") if settled else None)
                or r.get("date") or "")
        later = (d >= day) if before else (d > day)
        if not later:
            continue
        try:
            ratio = float(r.get("quantity") or 0.0) or 1.0
        except (TypeError, ValueError):
            ratio = 1.0
        for s, (at, f) in list(lots.items()):
            if at != old:
                continue
            if new == sym:
                total += pos[s] * f * ratio
                del lots[s]
            else:
                lots[s] = (new, f * ratio)
    return total


def last_entitled_trade_day(record: str, currency: str) -> Optional[str]:
    """The last trading day whose trade settles by `record` on the
    market's own calendar (the currency's: USD the US, CAD Canada) —
    the eve of the ex-date. The settlement cycle is the one of the
    trade's day, by the canonical calendar (lib/dates
    .last_trade_date_settling_by: T+3 before September 5 2017 in Canada
    and the US, T+2 after, T+1 from May 2024): a hardcoded T+2 before
    the T+1 move entitled a T+3-era purchase a day late (backlog
    TJ-0815, TJ-0826). None for a bad date."""
    from datetime import datetime
    from taxjson.lib.dates import last_trade_date_settling_by
    try:
        datetime.strptime(str(record or ""), "%Y-%m-%d")
    except ValueError:
        return None
    try:
        return last_trade_date_settling_by(record, currency or "USD")
    except ValueError:
        return None


def _max_held(rows, sym: str, pay: str, days: int, *,
              clock: bool = False, order: Optional[_BookOrder] = None) -> Optional[float]:
    """The most shares of `sym` the rows held at the end of any day of
    the `days` before `pay` (pay day included); None for a bad date."""
    from datetime import datetime, timedelta
    try:
        d0 = datetime.strptime(pay, "%Y-%m-%d")
    except ValueError:
        return None
    best = 0.0
    for k in range(days + 1):
        day = (d0 - timedelta(days=k)).strftime("%Y-%m-%d")
        best = max(best, held_as(rows, sym, day, clock=clock, order=order))
    return best


def _paid_on_shares(rows: List[Dict[str, Any]]) -> Iterable[Tuple[Dict[str, Any], float, str]]:
    """(row, the shares its words say it was paid on, "dividend" or
    "return of capital"), the rows that state them ("ON 500 SHS"). A return
    of capital is an ADJUST row of no quantity, its count in the words alone
    (TJ-6586); one a reversal of the same amount took back is none."""
    from taxjson.characterize.income_dating import is_return_of_capital
    from taxjson.lib.brokerages.base import _parse_div_qty_rate
    from taxjson.model import money as M
    back: Dict[Tuple[str, str, str, Any], int] = {}

    def _roc_key(r: Dict[str, Any], net: float) -> Tuple[str, str, str, Any]:
        return (str(r.get("symbol") or ""), str(r.get("source_account") or ""),
                str(r.get("currency") or ""), M.shown(abs(net), 2))
    paid = []
    for r in rows:
        action = r.get("action")
        if action not in ("DIVIDEND", "DIVIDEND_IN_LIEU", "ADJUST"):
            continue
        m = _DIV_QTY_ON_SHS_RE.search(str(r.get("description") or ""))
        try:
            net = r.get("net_amount") or 0.0
            if action != "ADJUST":
                stated = float(r.get("quantity") or 0.0) if m else 0.0
            elif not is_return_of_capital(r):
                continue
            else:
                if net > 0:
                    k = _roc_key(r, net)
                    back[k] = back.get(k, 0) + 1
                stated = (_parse_div_qty_rate(str(r["description"]), net)[0]
                          if m and net < 0 else 0.0)
        except (TypeError, ValueError):
            continue
        if stated > 0:
            paid.append((r, stated, net))
    for r, stated, net in paid:
        if r.get("action") != "ADJUST":
            yield r, stated, "dividend"
            continue
        k = _roc_key(r, net)
        if back.get(k):
            back[k] -= 1
        else:
            yield r, stated, "return of capital"


def income_share_mismatches(rows: List[Dict[str, Any]], account: str,
                            tol: float = 1e-4, *,
                            clock: bool = False) -> List[Dict[str, Any]]:
    """Dividend and return-of-capital rows (`_paid_on_shares`; each entry's
    `kind`) whose description STATES the share count ("ON 500 SHS") for
    more shares than the books held when the payment was earned. Entitlement is fixed at the record date, not the pay date:
    a sale after it (the dividend paid days or weeks later, the position
    0 by then) is no finding. With the record date (the row's, a .tt
    record=, or the "REC mm/dd/yy" its description prints) the books'
    SETTLED position that day is compared (T+3, T+2 or T+1 settlement: the
    holder of record), or the shares traded by the eve of the ex-date
    on the market's calendar (last_entitled_trade_day), whichever is
    more; with only the ex-date, the position at the end of
    the day before it; with neither, the most the books held at the end
    of any day of the INCOME_WINDOW_DAYS before the pay date. Reported:
    a payment on more shares than that (on a symbol never held: 0) — a
    payment on fewer shares (another broker account's part, a partial
    entitlement) is not. Rows of one broker account are compared with
    that account's rows (and the hand-written ones): one taxjson account
    may hold two brokers' accounts (a count the whole account held is
    accepted too)."""
    out: List[Dict[str, Any]] = []
    # Nothing below writes a row or a list of them: each list is put in
    # the books' order once (TJ-4981).
    order = _BookOrder()
    mine_of: Dict[str, List[Dict[str, Any]]] = {}
    for r, stated, kind in _paid_on_shares(rows):
        sym = str(r.get("symbol") or "")
        src = str(r.get("source_account") or "")
        mine = mine_of.get(src)
        if mine is None:
            mine = mine_of[src] = [
                t for t in rows
                if not src or not t.get("source_account")
                or t.get("source_account") == src]
        rec = _record_date_of(r)
        # (the listing's market decides the calendar: a US share paid
        # in CAD by a Canadian broker settles on US days)
        cur = ("USD" if sym.endswith(".US") else
               "CAD" if sym.rsplit(".", 1)[-1] in ("TO", "V", "CN", "NE")
               and "." in sym else str(r.get("currency") or "").upper())
        exd = str(r.get("ex_date") or "")
        pay = str(r.get("date") or "")

        def _held(book):
            # (through a ticker change after the date: the shares were
            # held under the old symbol then — held_as)
            if rec:
                # The settled position on the record date, or the shares
                # traded by the eve of the ex-date on the market's own
                # calendar (a broker's settle date can follow another
                # market's holiday), whichever is more.
                h = held_as(book, sym, rec, settled=True, clock=clock, order=order)
                eve = last_entitled_trade_day(rec, cur)
                if eve:
                    h = max(h, held_as(book, sym, eve, clock=clock, order=order))
                return h
            if exd:
                return held_as(book, sym, exd, before=True, clock=clock, order=order)
            return _max_held(book, sym, pay, INCOME_WINDOW_DAYS, clock=clock, order=order)
        held = _held(mine)
        if held is None:
            continue
        if rec:
            when, basis = rec, "record date"
        elif exd:
            when, basis = exd, "ex-date"
        else:
            when = pay
            basis = f"{INCOME_WINDOW_DAYS} days to the pay date"
        if held + tol >= stated:
            continue
        if mine is not rows and len(mine) != len(rows):
            # The whole account's position (a holding moved between the
            # account's brokers, rows stamped with another broker
            # account): enough there is no finding.
            alt = _held(rows)
            if alt is not None and alt + tol >= stated:
                continue
        out.append({"account": account, "symbol": sym, "date": pay,
                    "kind": kind,
                    "on": when, "basis": basis, "stated_shares": stated,
                    "books_shares": held,
                    "amount": float(r.get("net_amount") or 0.0),
                    "currency": r.get("currency") or ""})
    return out


# ------------------------------------------------------------------- costs

def _within(a: float, b: float, tol_abs: float, tol_rel: float) -> bool:
    return abs(a - b) <= max(tol_abs, tol_rel * max(abs(a), abs(b)))


def compare_cost(*, symbol: str, broker_cost: float, cost_currency: str,
                 cost_kind: str, position_currency: str, base: str,
                 country: str, filing: Optional[Dict[str, Any]],
                 own: Optional[float], native: Optional[Dict[str, Any]],
                 pooled: bool, roc: bool, tol_abs: float,
                 tol_rel: float, short: bool = False,
                 spinoff: bool = False) -> Dict[str, Any]:
    """One symbol's cost row. `filing`: the summed filing-books
    inventory entry (base currency) of the group's accounts; `own`: the
    accounts' own pre-pooling cost (base currency); `native`: the
    native-currency books entry. Returns {status: match | differs |
    n/a, books_cost, basis, diff, reasons, explained, note}."""
    usa = country == "usa"
    cur = (cost_currency or "").upper()
    base = (base or "").upper()
    pos_cur = (position_currency or "").upper()
    row: Dict[str, Any] = {"symbol": symbol, "broker_cost": broker_cost,
                           "cost_currency": cur, "cost_kind": cost_kind,
                           "books_cost": None, "basis": "", "diff": None,
                           "reasons": [], "explained": False, "note": ""}
    if cur == base or not cur:
        if filing is None:
            row.update(status="n/a", note="no books cost for it")
            return row
        if filing.get("unknown_cost"):
            # Units whose cost the books do not know (an OPENING
            # cost=unknown line): their 0 is no cost, so a broker's 0
            # is not a match (backlog TJ-0818).
            row.update(status="n/a", note="the books' cost is unknown "
                                          "(an opening line's cost=unknown)")
            return row
        books = float(filing["total_cost"])
        row.update(books_cost=books, basis="filing books "
                   + ("(FIFO lots, wash-adjusted)" if usa else
                      "(s.47 ACB)"))
    else:
        if native is None or (native.get("currency") or "").upper() != cur:
            row.update(status="n/a",
                       note=f"no {cur} books for it (the books are in "
                            f"{base})")
            return row
        if native.get("unknown_cost"):
            row.update(status="n/a", note="the books' cost is unknown "
                                          "(an opening line's cost=unknown)")
            return row
        books = float(native["total_cost"])
        row.update(books_cost=books,
                   basis=f"native {cur} books (this account's own cost: "
                         f"no {'wash-sale additions' if usa else 'superficial-loss additions, no s.47 pooling'})")
    if short and books * broker_cost < 0:
        # A short position's cost is its opening proceeds: the books
        # carry it negative (the inventory convention), some reports
        # positive — compared as magnitudes.
        books, broker_cost = abs(books), abs(broker_cost)
        row.update(books_cost=books, broker_cost=broker_cost)
    diff = books - broker_cost
    row["diff"] = diff
    if _within(books, broker_cost, tol_abs, tol_rel):
        row["status"] = "match"
        return row
    row["status"] = "differs"
    reasons: List[str] = []
    explained = False
    in_filing = row["basis"].startswith("filing")
    deferred = float((filing or {}).get("deferred_wash") or 0.0)
    if in_filing and abs(deferred) > 0.005:
        reasons.append("wash-sale" if usa else "superficial-loss")
        if _within(books - deferred, broker_cost, tol_abs, tol_rel):
            explained = True
    if in_filing and not usa and pooled:
        reasons.append("pooled")
        if own is not None and _within(own, broker_cost, tol_abs,
                                       tol_rel):
            explained = True
    if roc:
        reasons.append("return-of-capital")
    if spinoff:
        reasons.append("spin-off")
    if (in_filing and not usa and cur == base and pos_cur
            and pos_cur != base):
        reasons.append("broker-fx")
    if cost_kind == "lot basis" and not usa:
        reasons.append("lot-basis")
    if usa and cost_kind == "lot basis":
        reasons.append("lot-method")
    if not reasons:
        reasons.append("unexplained")
    row["reasons"] = reasons
    row["explained"] = explained
    return row


REASON_TEXT = {
    "superficial-loss": "the books' ACB carries denied superficial "
                        "losses (s.53(1)(f)); a broker's book value "
                        "does not",
    "pooled": "the books average the same shares in your other taxable "
              "accounts (s.47); the broker shows this account's own "
              "cost",
    "return-of-capital": "the books lowered the cost for a return of "
                         "capital the broker may not have applied",
    "spin-off": "a spin-off's election moved part of the parent's cost "
                "to the new shares; the broker may split it differently, "
                "or not at all",
    "broker-fx": "the broker converted a foreign listing's cost at its "
                 "own rates; the books use each purchase day's Bank of "
                 "Canada rate",
    "lot-basis": "the broker's cost is its lot basis; Canadian ACB is "
                 "the average cost of all identical shares",
    "wash-sale": "the books' basis carries wash-sale additions "
                 "(§1091(d)); a broker shows only washes inside the same "
                 "account",
    "lot-method": "the broker may match sales to lots by another method "
                  "than FIFO",
    "unexplained": "none of the known differences closes it: a missing "
                   "or mis-costed purchase, an opening line's cost, or "
                   "the broker's own error",
}
