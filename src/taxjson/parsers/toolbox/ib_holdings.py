"""Bound dated IB listing evidence to matching snapshots and covered periods.

This assembles already normalized position events. The IB parser supplies its
existing quantity replay; no second interpretation of corporate actions lives
here. An unproved interval returns None, preserving the parser's warning.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
import math
from typing import Any, Callable


@dataclass
class StatementHoldings:
    account: str
    start: str
    end: str
    events: list[dict[str, Any]]
    snapshot: dict[str, float] | None
    activity: bool


def _covered(statements, left, right):
    next_day = date.fromisoformat(left) + timedelta(days=1)
    last_day = date.fromisoformat(right)
    for st in sorted(statements, key=lambda st: st.start):
        if not st.activity or not st.start or not st.end:
            continue
        start, end = date.fromisoformat(st.start), date.fromisoformat(st.end)
        if start > next_day:
            continue
        if end >= next_day:
            if end >= last_day:
                return True
            next_day = end + timedelta(days=1)
    return False


def _events(statements, left, right):
    """The maximum multiplicity of each position event in any one export.

    The caller has already canonicalized broker execution identities into
    fill descriptions. Distinct named executions stay distinct even where
    their other fields match and each export carries just one of them.
    """
    counts: Counter = Counter()
    samples = {}
    fields = ('action', 'symbol', 'symbol_new', 'date', 'time', 'quantity',
              'price', 'currency', 'open_close', 'description')
    for st in statements:
        here: Counter = Counter()
        for tx in st.events:
            if left < str(tx.get('date') or '') <= right:
                key = tuple(tx.get(field) for field in fields)
                here[key] += 1
                samples.setdefault(key, tx)
        counts |= here
    return [samples[key] for key, count in counts.items() for _ in range(count)]


def holding_dates(statements: list[StatementHoldings], replay: Callable,
                  split_symbol: Callable) -> Callable:
    """Return (account, root, day) -> held suffixes, or None if unproved.

    Both snapshots belong to the exact, known broker account. The earlier
    snapshot precedes the payment, the later one includes it. Trades-section
    coverage must connect them; an income-only file cannot fill a history gap.
    A replay must agree with every listing of this root in the closing snapshot.
    Conflicting snapshots, unknown accounts and unsupported events are not
    evidence that a listing was absent.
    """
    by_account: dict[str, list[StatementHoldings]] = {}
    for st in statements:
        if st.account and st.start and st.end:
            by_account.setdefault(st.account, []).append(st)
    cache = {}

    def held(account, root, day):
        key = account, root, day
        if key in cache:
            return cache[key]
        cache[key] = None
        group = by_account.get(account, [])
        snapshots: dict[str, list[dict[str, float]]] = {}
        for st in group:
            if st.snapshot is not None:
                snapshots.setdefault(st.end, []).append(st.snapshot)
        before = [d for d in snapshots if d < day]
        after = [d for d in snapshots if d >= day]
        if not before or not after:
            return None
        left, right = max(before), min(after)
        if not _covered(group, left, right):
            return None
        events = _events(group, left, right)
        roots = {root}
        # Both sides of a ticker change must reconcile, including chains.
        for _ in events:
            linked = set()
            for tx in events:
                old, new = (split_symbol(tx.get(f) or '')[0]
                            for f in ('symbol', 'symbol_new'))
                if tx.get('action') == 'SPLIT' and new and roots & {old, new}:
                    linked.update((old, new))
            if linked <= roots:
                break
            roots.update(linked)
        symbols = {symbol for d in (left, right) for snap in snapshots[d]
                   for symbol in snap if split_symbol(symbol)[0] in roots}
        for tx in events:
            for field in ('symbol', 'symbol_new'):
                symbol = tx.get(field) or ''
                if split_symbol(symbol)[0] in roots:
                    symbols.add(symbol)
        if not symbols or any(not split_symbol(s)[1] for s in symbols):
            return None
        for d in (left, right):
            for symbol in symbols:
                values = [snap.get(symbol, 0.0) for snap in snapshots[d]]
                if any(not math.isfinite(v) or abs(v - values[0]) > 1e-9
                       for v in values):
                    return None
        quantity = replay(events, known_opening=snapshots[left][0], quantities=True)
        for symbol in symbols:
            listing = split_symbol(symbol)
            actual = quantity(listing, right)
            expected = snapshots[right][0].get(symbol, 0.0)
            if not math.isfinite(actual) or abs(actual - expected) > 1e-9:
                return None
        result = {split_symbol(symbol)[1] for symbol in symbols
                  if split_symbol(symbol)[0] == root
                  and abs(quantity(split_symbol(symbol), day)) > 1e-9}
        cache[key] = result
        return result

    return held
