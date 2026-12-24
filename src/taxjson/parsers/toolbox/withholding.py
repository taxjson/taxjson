"""The parse stage's ticker.map WITHHOLD step (backlog TJ-6176): the
payer's rate on a dividend whose export gives only the net, which the
parser books at the assumed 15% (RBC Direct's NON-RES TAX WITHHELD rows,
lib/assumed_withholding). taxjson-brokerage runs it once over an
account's exports, before the rows are hashed (`restate_withholding`)."""
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from taxjson.lib.markets import WithholdLine, in_force, overrides, ticker_map_path
from taxjson.model import money as M
from taxjson.model.transaction import (WITHHOLDING_ASSUMED, WITHHOLDING_ASSUMED_RATE,
                                       WITHHOLDING_STATED)

# {(map path, its modification time): the map's GLOBAL renames}
_RENAMES: Dict[Tuple[str, float], Dict[str, str]] = {}
_INCOME = ("DIVIDEND", "DIVIDEND_IN_LIEU")
# The parser's TAX row of a payment it grossed: its dividend row's
# description and this (lib/brokerages/rbc_direct `_build_dividend`).
_IMPLIED = " (Implied Tax)"


def _renames(path: str) -> Dict[str, str]:
    """The GLOBAL (and undated RENAME) renames of the map at `path`, as the
    merge applies them to the native books (lib/ticker_map_rules
    `merge_renames`); {} for a map that cannot be read (`tjs run`
    refuses it up front, naming the line)."""
    from taxjson.lib.map_file import parse_map_file
    from taxjson.lib.ticker_map_rules import merge_renames
    try:
        key = (path, os.stat(path).st_mtime)
    except OSError:
        return {}
    if key not in _RENAMES:
        try:
            ren = merge_renames(parse_map_file(Path(path))[0], False)
        except (OSError, ValueError):
            ren = {}
        _RENAMES.clear()
        _RENAMES[key] = ren
    return _RENAMES[key]


def _row(t: Dict[str, Any]) -> Tuple[str, str, str]:
    return (str(t.get("account") or ""), str(t.get("date") or "")[:10],
            str(t.get("currency") or "").upper())


def restate_withholding(rows: List[Dict[str, Any]],
                        listing_fixes: Optional[Dict[str, str]] = None) -> None:
    """Each payment of `rows` (an account's exports, as parsed) the parser
    grossed from its net at the assumed rate (its DIVIDEND or
    DIVIDEND_IN_LIEU row and the implied TAX row, both marked
    WITHHOLDING_ASSUMED), in place. Its symbol is read as the books show
    it: the parser's (an EXTRACT line's already: RBC Direct's parser
    applies them as it reads), through the listing fix (`listing_fixes`,
    lib/listing_suffix) and the map's GLOBAL renames; both rows record it
    (`withholding_symbol`, the one the warning names). The WITHHOLD line in force on its date for
    that symbol re-grosses it from its own net (gross net / (1 - rate),
    the tax the difference, cut as the parser cuts) and both rows record
    WITHHOLDING_STATED, the rate and the line as it reads
    (`withholding_line`). A reversal (a negative net) takes the rate of
    the payment it reverses, the latest row of the exports with that
    symbol, currency and action (a dividend's of a dividend, a payment in
    lieu's of a payment in lieu) whose net is its opposite paid on an
    earlier day, however long before (with none, one paid that day: the
    same line, the same figures), and records its date
    (`withholding_reverses`: lib/assumed_withholding `reversal_pairs`
    finds the payment by it); with none, the line in force on its own
    date. A TAX row it cannot find leaves the payment as it is (the
    run's check names a line that then misses it)."""
    from taxjson.lib.assumed_withholding import gross_up
    from taxjson.lib.ticker_map_rules import map_symbol
    from taxjson.parsers.toolbox.descriptions import _parse_div_qty_rate
    path = ticker_map_path()
    ren = _renames(path) if path else {}
    lines = overrides().withhold if path else {}
    taxes: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
    for r in rows:
        desc = str(r.get("description") or "")
        if (str(r.get("action") or "").upper() == "TAX" and desc.endswith(_IMPLIED)
                and r.get("withholding_basis") == WITHHOLDING_ASSUMED):
            key = _row(r) + (desc[:-len(_IMPLIED)], M.of(r.get("net_amount") or 0))
            taxes.setdefault(key, []).append(r)
    done: List[Tuple[str, str, str, Any, Dict[str, Any], str]] = []
    pays = [d for d in rows if str(d.get("action") or "").upper() in _INCOME
            and d.get("withholding_basis") == WITHHOLDING_ASSUMED]
    # A day's payments before its reversals: one reversed the day it was
    # paid, with no such payment on an earlier day, is linked to it too
    # (TJ-6176).
    for d in sorted(pays, key=lambda r: (str(r.get("date") or "")[:10],
                                         (r.get("net_amount") or 0.0) < 0)):
        net = d.get("net_amount") or 0.0
        act = str(d.get("action") or "").upper()
        raw = str(d.get("symbol") or "").strip().upper()
        sym = map_symbol((listing_fixes or {}).get(raw, raw), ren)
        _acct, day, cur = _row(d)
        tkey = _row(d) + (str(d.get("description") or ""),
                          M.of(gross_up(net, WITHHOLDING_ASSUMED_RATE)[1]))
        twins = taxes.get(tkey) or []
        t = twins.pop(0) if twins else None
        facts: Dict[str, Any] = {"withholding_symbol": sym}
        reversed_ = [p for p in done if p[0] == sym and p[1] == cur and p[2] <= day
                     and p[3] == -M.of(net) and p[5] == act] if net < 0 else []
        reversed_ = [p for p in reversed_ if p[2] < day] or reversed_
        if reversed_:
            facts["withholding_reverses"] = reversed_[-1][2]
            facts.update(reversed_[-1][4])
        else:
            ln: Optional[WithholdLine] = in_force(lines.get(sym), day)
            if ln is not None:
                facts.update(withholding_basis=WITHHOLDING_STATED, withholding_rate=ln.rate,
                             withholding_line=f"{ln.where}: {ln.line}")
        stated: Dict[str, Any] = {k: facts.pop(k) for k in (
            "withholding_basis", "withholding_rate", "withholding_line") if k in facts}
        if stated and t is not None:
            gross, tax = gross_up(net, stated["withholding_rate"])
            d.update(gross_amount=gross,
                     price=_parse_div_qty_rate(str(d.get("description") or ""), gross)[1],
                     **stated)
            t.update(net_amount=tax, **stated)
        else:
            stated = {}
        d.update(facts)
        if t is not None:
            t.update(facts)
        done.append((sym, cur, day, M.of(net), stated, act))
