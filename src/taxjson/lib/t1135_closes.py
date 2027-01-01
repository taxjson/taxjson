"""What the T1135 leaves out of its cost because the broker marked a trade
CLOSE and the files hold no position it closed (tax-logic CA-RPT-19;
backlog TJ-6520).

The engine books such a trade against a position opened before the files
(CA-ACB-11) and keeps the units on record (lib/unbacked_close
OPENINGS_KEY). `Closes` reads that record, and nothing else, for the form:

* a purchase the books take as the cover of a short adds no long. If the
  mark is wrong, or says C;O (the fill opened a position too), the units
  were held from that day, and their cost belongs in the test: the form
  walks the year again on an engine run that reads these rows with no mark
  (`unmarked`), and a firm "no T1135 required" must stand there too;
* a sale the books take as the close of a long says the units were held
  until that day, at a cost the files do not give: a row of unknown cost
  (`held`), as any property bought before the files.

Each is named on the form (`closes_not_counted`), whatever the verdict.
"""
from bisect import bisect_right
from dataclasses import replace
from datetime import date as _date, timedelta
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple

from taxjson.lib import cost_timeline as _CT
from taxjson.lib.futures import is_plain_future
from taxjson.lib.option_symbols import parse_option_expiry
from taxjson.lib.unbacked_close import close_marks
from taxjson.lib.unit_balance import _settle_lag_factors
from taxjson.model import money as M


def unmarked(txs: List[Any], rows: Iterable[Tuple[str, str]]) -> List[Any]:
    """`txs` (the engine's), the `rows` among them, (account, id), with
    nothing the broker says of what they close (close_marks)."""
    which = set(rows)
    return [replace(t, open_close="", description="")
            if (str(t.account or ""), str(t.id or "")) in which else t for t in txs]


class _Trade:
    """The units of a marked row that closed a position the files do not
    hold: `units` as the row gives them, `cost` what a purchase paid for them
    (None: a sale), `day` its date on the books' basis, `names` the symbols
    the units can have on the form."""

    def __init__(self, row: Dict[str, Any], units: Any, day: str) -> None:
        """`units`: signed as the row's (a purchase above zero)."""
        self.account, self.symbol = str(row.get("account") or ""), str(row.get("symbol") or "")
        self.id, self.date, self.day = str(row.get("id") or ""), str(row.get("date") or ""), day
        self.units, whole = abs(units), abs(M.of(row.get("quantity") or 0))
        self.cost = (abs(M.of(row.get("net_amount") or 0)) * self.units / whole
                     if units > 0 and whole else None)
        self.codes, self.names = close_marks(row) or ("C",), {self.symbol}

    def entry(self) -> Dict[str, Any]:
        """The report's `closes_not_counted` entry."""
        return {"account": self.account, "symbol": self.symbol, "date": self.date,
                "action": "sell" if self.cost is None else "buy",
                "units": M.units(self.units, 6),
                "cost": None if self.cost is None else M.shown(self.cost, 2),
                "open_close": ";".join(self.codes), "also_opens": "O" in self.codes}


class _Pools:
    """The units and the cost of the pools of `kin`, summed, at the end of
    each day they changed in an engine pass (its cost timeline)."""

    def __init__(self, timeline: Dict[str, Any], kin: FrozenSet[str]) -> None:
        now: Dict[Tuple[str, str], Tuple[Any, Any]] = {}
        self.at: Dict[str, Tuple[Any, Any]] = {}
        for r in _CT.rows(timeline):
            if r.get("symbol") in kin:
                now[str(r.get("account") or ""), str(r["symbol"])] = (
                    M.of(r.get("qty") or 0), M.of(r.get("total_cost") or 0))
                self.at[str(r.get("date") or "")] = (
                    M.units(sum((q for q, _c in now.values()), M.of(0)), 6),
                    M.units(sum((c for _q, c in now.values()), M.of(0)), 6))
        self.days = sorted(self.at)

    def on(self, day: str) -> Tuple[Any, Any]:
        """(units, cost) at the end of `day`, whatever the sign."""
        i = bisect_right(self.days, day)
        return self.at[self.days[i - 1]] if i else (0.0, 0.0)

    def long(self, day: str) -> Tuple[Any, Any]:
        """`on`, nil while it is not long."""
        units, cost = self.on(day)
        return (units, cost) if units > 0 else (0.0, 0.0)


class Closes:
    """The record's trades that bear on `year` (the module docstring).

    `rows`: the base books' rows; `openings`: the engine's record;
    `basis`: "settle" or "trade", the days'."""

    def __init__(self, rows: List[Dict[str, Any]], openings: Iterable[Dict[str, Any]],
                 year: int, basis: str) -> None:
        self._y0, self._y1, self._basis = f"{year}-01-01", f"{year}-12-31", basis
        self.rows = rows
        self.buys: List[_Trade] = []
        self.sales: List[_Trade] = []
        self._changes: List[Tuple[str, str, str]] = []
        openings = list(openings)
        if not openings:
            return
        by_id = {(str(t.get("account") or ""), str(t.get("id") or "")): t for t in rows}
        factor = _settle_lag_factors(rows)
        self._changes = sorted((self._day(t), str(t.get("symbol") or ""), str(t.get("symbol_new")))
                               for t in rows if str(t.get("action") or "").upper() == "SPLIT"
                               and t.get("symbol_new") and t.get("symbol_new") != t.get("symbol"))
        for e in openings:
            a, k = str(e.get("account") or ""), str(e.get("close") or "")
            row = by_id.get((a, k)) or by_id.get((a, k.removesuffix("#2")))
            # (a futures contract has no cost of its own to leave out)
            if row is None or is_plain_future(str(row.get("symbol") or "")):
                continue
            t = _Trade(row, -M.of(e.get("quantity") or 0)
                       / M.of(factor.get(id(row), 1.0)), self._day(row))
            if t.cost is not None:
                if t.day <= self._y1:
                    self.buys.append(t)
                for day, old, new in self._changes:       # the names it had since
                    if day >= t.day and old in t.names:
                        t.names.add(new)
            elif t.day >= self._y0:
                self.sales.append(t)
                for day, old, new in reversed(self._changes):     # its name at the year's end
                    if self._y1 < day <= t.day and new in t.names:
                        t.names = {old}

    def _day(self, t: Dict[str, Any]) -> str:
        a, b = ("date", "date_settle") if self._basis == "trade" else ("date_settle", "date")
        return str(t.get(a) or t.get(b) or "")

    def held(self, key_of: Callable[[str, str], str],
             foreign: Callable[[str], bool]) -> Dict[str, List[_Trade]]:
        """{row key: the sales} of foreign property held in the year at a
        cost the files do not give: sold in it, or after it by an account
        whose files begin before its end. (`key_of(symbol, account)`: the
        form's row of a holding; `foreign(key)`: whether it is on the form.)"""
        out: Dict[str, List[_Trade]] = {}
        for t in self.sales:
            symbol, = t.names
            if (parse_option_expiry(symbol) or self._y0) < self._y0 or t.day > self._y1 and not any(
                    str(r.get("account") or "") == t.account and self._day(r) <= self._y1
                    for r in self.rows):
                continue
            k = key_of(symbol, t.account)
            if foreign(k):
                out.setdefault(k, []).append(t)
        return out

    def bearing(self, buys: List[_Trade], counted: Dict[str, Any],
                longer: Optional[Dict[str, Any]]) -> List[_Trade]:
        """Those of `buys` that can change what is held in the year: those of
        it, and one of an earlier year unless the pool was empty since with
        them held and without. `counted`, `longer`: the cost timelines of the
        form's engine pass and of the one with them held long (None: the books
        cannot be read so, and an earlier year's counts)."""
        def gone(t: _Trade) -> bool:
            if longer is None or (parse_option_expiry(t.symbol) or self._y0) < self._y0:
                return longer is not None
            both = [_Pools(tl, self._kin(t.symbol)) for tl in (counted, longer)]
            return any(not any(p.on(d)[0] for p in both)
                       for p in both for d in p.days if t.day <= d < self._y0)
        return [t for t in buys if t.day >= self._y0 or not gone(t)]

    def not_counted(self, mine: List[_Trade], counted: Dict[str, Any],
                    longer: Optional[Dict[str, Any]], cust: Any,
                    foreign: Callable[[str], bool]) -> List[_Trade]:
        """Those of `mine` (bearing) the form names: of foreign property, and
        of an earlier year only where the pool held long in the year is
        another with them. `cust`: the Custody with them held long. A Canadian
        issuer's in an account in Canada is named where another account holds
        the share abroad (the pool's average)."""
        eve = (_date.fromisoformat(self._y0) - timedelta(days=1)).isoformat()
        abroad = {s for s, _a, *_ in cust.keys.values()}

        def moves(t: _Trade) -> bool:
            if longer is None:
                return True
            a, b = (_Pools(tl, self._kin(t.symbol)) for tl in (counted, longer))
            return any(a.long(d) != b.long(d)
                       for d in [eve] + a.days + b.days if eve <= d <= self._y1)
        return [t for t in mine if any(
            foreign(cust.key_of(n, t.account)) or n in abroad for n in t.names)
            and (t.day >= self._y0 or moves(t))]

    def averaged(self, doubted: List[_Trade], longer: Any,
                 foreign: Callable[[str], bool]) -> List[_Trade]:
        """Those of `doubted` (not_counted) with which all held is not the
        most the year can be. A Canadian issuer's row abroad is at the average
        cost of the pool, every account's: a cheap purchase held can hide what
        a dear one alone would cost. So where the security is held abroad in
        the year and has two of them (but in one account abroad that is all
        the pool, where each adds to the cost), or has one in an account in
        Canada, which bears on the form only through that average, beside one
        of another security (backlog TJ-6520)."""
        out: List[_Trade] = []
        for kin in {self._kin(t.symbol) for t in doubted}:
            mine = [t for t in doubted if t.symbol in kin]
            accounts = {str(r.get("account") or "") for r in self.rows
                        if r.get("symbol") in kin and str(r.get("action") or "").upper()
                        not in ("SPLIT", "DIVIDEND")}
            home = any(longer.key_of(t.symbol, t.account) not in longer.keys for t in mine)
            if (len(mine) > 1 and len(accounts) > 1 or home and len(doubted) > 1) and any(
                    self._abroad(longer, foreign, a, n) for a in accounts for n in kin):
                out += mine
        return out

    def _kin(self, symbol: str) -> FrozenSet[str]:
        """The symbols whose pools are one with `symbol`'s by the year's end:
        its ticker changes and mergers, before and after."""
        kin, size = {symbol}, 0
        while len(kin) > size:
            size = len(kin)
            for day, old, new in self._changes:
                if day <= self._y1 and (old in kin or new in kin):
                    kin |= {old, new}
        return frozenset(kin)

    def _abroad(self, longer: Any, foreign: Callable[[str], bool],
                account: str, name: str) -> bool:
        """Units of a Canadian issuer's `name` are on the form in the year,
        held or bought in it by `account`, outside Canada."""
        k = longer.key_of(name, account)
        if k not in longer.keys or not foreign(k):
            return False
        eve = (_date.fromisoformat(self._y0) - timedelta(days=1)).isoformat()
        ours = [r for r in self.rows if str(r.get("account") or "") == account
                and name in (r.get("symbol"), r.get("symbol_new"))
                and self._y0 <= self._day(r) <= self._y1]
        return any(longer.long_at(account, name, d, self._basis, None, {}) > 1e-6
                   for d in {eve} | {self._day(r) for r in ours}) or any(
            str(r.get("action") or "").upper() != "SPLIT"
            and M.of(r.get("quantity") or 0) > 0 for r in ours)
