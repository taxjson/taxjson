"""Compare stock-day orders when the input supplies no broker clock.

The real engine supplies both answers. These probes never replace its
chosen result, and their diagnostics cannot leak into the real run.
"""
import contextlib
import copy
import io
import itertools
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal

from taxjson.lib.country import is_usa
from taxjson.lib.futures import is_plain_future
from taxjson.lib.option_symbols import (
    is_option_symbol, parse_option_underlying, root_matches_stock)
from taxjson.lib.out import END_OF_RUN_MARK
from taxjson.lib.stage_msg import emit_line

_MAX_REPLAYS = 24      # orders tried per day
_MAX_WORK = 48         # rows replayed in all, in books
_ZERO = Decimal(0)
_PRECISION = Decimal("0.000000001")
_AMOUNTS = ("gain", "raw_gain", "disallowed_amount",
            "permanently_disallowed")


def _candidates(transactions):
    groups = defaultdict(list)
    for i, tx in enumerate(transactions):
        if (tx.action == "BUYSELL" and not tx.type
                and not is_option_symbol(tx.symbol) and not is_plain_future(tx.symbol)):
            groups[(tx.account, tx.symbol, tx.date)].append(i)
    return [(key, indices) for key, indices in sorted(groups.items())
            if all(transactions[i].no_clock for i in indices)
            and any(transactions[i].quantity > 0 for i in indices)
            and any(transactions[i].quantity < 0 for i in indices)]


def _number(value):
    return Decimal(str(value or 0)).quantize(_PRECISION)


def _fingerprint(result, req):
    """Annual figures, held cost and unknown-history state, without row order."""
    totals = defaultdict(lambda: [_ZERO] * len(_AMOUNTS))
    date_key = "date_settle" if req.effective_tax_date() == "settle" else "date"
    for row in result.get("transactions", ()):
        year = (row.get(date_key) or row.get("date") or "")[:4]
        key = (year, row.get("symbol"), row.get("account"), row.get("term"),
               row.get("currency"), bool(row.get("tainted")))
        for i, field in enumerate(_AMOUNTS):
            totals[key][i] += Decimal(str(row.get(field) or 0))
    annual = {key: tuple(value.quantize(_PRECISION) for value in values)
              for key, values in totals.items()}
    fields = ("symbol", "account", "currency")
    if is_usa(req.country):
        fields += ("holding_start_date", "last_acq_date")
    holdings = []
    for name in ("inventory", "inventory_year_end"):
        rows = result.get(name) or []
        holdings.append(sorted((tuple(str(row.get(k) or "") for k in fields),
                                tuple(_number(row.get(k)) for k in
                                      ("qty", "total_cost", "deferred_wash")))
                               for row in rows))
    manual = result.get("unbacked_closes") or result.get("manual_reporting_required") or []
    return annual, holdings, manual


def _alike(tx):
    """What a fill is to the engines: everything but its identity and its clock."""
    return repr(replace(tx, id=None, time="", broker_time=""))


def _orders(transactions, indices):
    """Every order of the day's fills that differs to the engines from the export's, each
    once: fills alike but for their id and clock are interchangeable, so a swap of two
    of them is no other order. The two extremes first (buys first, sells first), then
    the rest lazily, in an order that does not depend on the fills' number."""
    kinds = {}
    for i in sorted(indices, key=lambda i: (transactions[i].time, i)):
        kinds.setdefault(_alike(transactions[i]), []).append(i)
    names = sorted(kinds)

    def spelled(order):
        return tuple(_alike(transactions[i]) for i in order)

    def placed(sequence):
        used = dict.fromkeys(names, 0)
        out = []
        for name in sequence:
            out.append(kinds[name][used[name]])
            used[name] += 1
        return tuple(out)

    def every(left, prefix):
        if len(prefix) == len(indices):
            yield tuple(prefix)
            return
        for name in names:
            if left[name]:
                left[name] -= 1
                prefix.append(name)
                yield from every(left, prefix)
                prefix.pop()
                left[name] += 1

    seen = {spelled(sorted(indices, key=lambda i: (transactions[i].time, i)))}
    extremes = (spelled(sorted(indices, key=lambda i: (
        (transactions[i].quantity < 0) == buys_first, transactions[i].time, i)))
        for buys_first in (True, False))
    for sequence in itertools.chain(
            extremes, every({name: len(kinds[name]) for name in names}, [])):
        if sequence not in seen:
            seen.add(sequence)
            yield placed(sequence)


def _ordered(transactions, indices, order):
    """Give the alternate order unique clocks; keep all original trade identities."""
    rows = copy.deepcopy(transactions)
    times = sorted(transactions[i].time or "00:00:00" for i in indices)
    start = sum(int(part) * factor for part, factor in
                zip(times[0].split(":"), (3600, 60, 1)))
    start = min(start, 86400 - len(indices))
    for rank, i in enumerate(order):
        seconds = start + rank
        clock = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        rows[i] = replace(rows[i], time=clock)
    return rows


def _stem(symbol):
    """A symbol's company, coarsely: an option's underlying, no market suffix."""
    text = parse_option_underlying(symbol) or symbol or ""
    head, dot, tail = text.rpartition(".")
    return head if dot and tail.isalpha() and len(tail) <= 3 and head else text


def _families(books):
    """{symbol: its family}: the symbols any row ties together (a ticker change or an
    exchange's two symbols, an exercise's share listing, an option and the listings
    its root names), found coarsely: a family too wide costs time, never a figure."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a, b):
        if a and b:
            parent[find(a)] = find(b)

    for rows in books:
        for tx in rows:
            join(tx.symbol, _stem(tx.symbol))
            join(tx.symbol, tx.symbol_new)
            join(tx.symbol, getattr(tx, "exercise_of", "") or "")
            event = getattr(tx, "corp_event_id", "") or ""
            if event:       # a spin-off's parent and child: one event's rows
                join(tx.symbol, "\x00event:" + event)
    stems = sorted({_stem(s) for s in list(parent)})
    roots = [s for s in stems if s]
    for root in roots:
        for stock in roots:
            if root != stock and root_matches_stock(root, stock):
                join(root, stock)
    return {symbol: find(symbol) for symbol in list(parent)}


def _of(fingerprint, symbols):
    """A fingerprint's part about `symbols` (None when a part names no symbol)."""
    annual, holdings, manual = fingerprint
    kept = []
    for entry in manual:
        if not isinstance(entry, dict):
            return None
        if entry.get("symbol") in symbols:
            kept.append(entry)
    return ({key: value for key, value in annual.items() if key[1] in symbols},
            [[row for row in rows if row[0][0] in symbols] for rows in holdings], kept)


def _replay(rules, rows, options):
    kw = copy.deepcopy(options)
    kw["trace"] = False
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return rules.compute_gains(rows, **kw)


class _Day:
    """A family's replays: on its rows alone when those rows give the family's figures
    of the whole book (checked once per family, not assumed), else on the whole book."""

    def __init__(self, rules, transactions, options, req, actual, symbols):
        self.rules, self.req = rules, req
        self.rows, self.options, self.actual = transactions, options, actual
        self.keep = list(range(len(transactions)))
        self.checked = 0
        keep = [i for i, tx in enumerate(transactions) if tx.symbol in symbols]
        others = [name for name in ("sheltered_transactions", "affiliated_transactions")
                  if options.get(name)]
        part = dict(options)
        for name in others:
            part[name] = [tx for tx in options[name] if tx.symbol in symbols]
        if len(keep) < len(transactions) or any(
                len(part[name]) < len(options[name]) for name in others):
            self.checked = len(keep) + sum(len(part[name]) for name in others)
            whole = _of(actual, symbols)
            try:
                alone = _fingerprint(_replay(
                    rules, [copy.deepcopy(transactions[i]) for i in keep], part), req)
            except ValueError:
                alone = None
            if whole is not None and alone is not None and _of(alone, symbols) == whole:
                self.rows = [transactions[i] for i in keep]
                self.options, self.actual, self.keep = part, alone, keep
        self.cost = len(self.rows) + sum(len(self.options[name]) for name in others)

    def differs(self, indices, order):
        place = {i: n for n, i in enumerate(self.keep)}
        rows = _ordered(self.rows, [place[i] for i in indices], [place[i] for i in order])
        return _fingerprint(_replay(self.rules, rows, self.options), self.req) != self.actual


def warn_order_sensitivity(rules, transactions, result, req, options):
    """Say each ambiguous stock day whose order changes a figure, or that the bounded
    check could not settle. Each day has its own budget of orders (`_MAX_REPLAYS`). The
    rows replayed in all are bounded too, at `_MAX_WORK` times the book's rows (a
    family's own check of its part among them): the days left when that is spent are
    said in one line, not one each."""
    if req is None or req.registered_book or req.spot_crypto:
        return
    candidates = _candidates(transactions)
    if not candidates:
        return
    actual = _fingerprint(result, req)
    others = [options.get(name) or () for name in
              ("sheltered_transactions", "affiliated_transactions")]
    families = _families([transactions, *others])
    work = _MAX_WORK * max(1, len(transactions) + sum(map(len, others)))
    replays = {}
    left = []
    for (account, symbol, day), indices in candidates:
        reason = ""
        probes = 0
        family = families.get(symbol)
        for order in _orders(transactions, indices):
            if probes >= _MAX_REPLAYS or len(indices) > 86400:
                reason = "the bounded order check could not verify this day"
                break
            try:
                if family not in replays:
                    if work <= 0:
                        left.append((day, symbol, account))
                        break
                    replays[family] = _Day(
                        rules, transactions, options, req, actual,
                        {s for s, f in families.items() if f == family})
                    work -= replays[family].checked
                if work < replays[family].cost:
                    left.append((day, symbol, account))
                    break
                probes += 1
                work -= replays[family].cost
                changed = replays[family].differs(indices, order)
            except ValueError:
                # A refused alternate is unresolved evidence, not grounds
                # to discard the actual engine's accepted books.
                reason = "the engine could not verify an alternate trade order"
                break
            if changed:
                reason = "possible trade orders change annual figures or held cost"
                break
        if reason:
            emit_line(f"warning: ATTENTION: {END_OF_RUN_MARK}same-day order: "
                      f"{symbol} ({account}) {day}: the export supplies no trade times; "
                      f"{reason}. The books keep the export's order. Verify the order "
                      f"with the broker and supply timed transactions before relying on these figures.")
    if left:
        symbols = sorted({f"{symbol} ({account})" for _day, symbol, account in left})
        emit_line(f"warning: ATTENTION: {END_OF_RUN_MARK}same-day order: {len(left)} more "
                  f"day(s) of buys and sells with no trade times, from {min(left)[0]} to "
                  f"{max(left)[0]} ({', '.join(symbols[:6])}"
                  f"{' and others' if len(symbols) > 6 else ''}): the bounded order check "
                  f"could not verify them (its work limit was reached). The books keep the "
                  f"export's order. Verify the order with the broker and supply timed "
                  f"transactions before relying on these figures.")
