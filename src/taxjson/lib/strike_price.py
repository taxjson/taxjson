"""A share row's price in the currency of an option's strike (TJ-6417).

An option's strike is parsed from its symbol, in the currency its contracts
trade in; the books' prices are converted (bin/taxjson_convert_currency), so a
delivery at a US$5.00 strike reads 7.00 in Canadian books at 1.40, and an
unrelated US$4.00 purchase reads 5.00 at 1.25.

The books' pairing (engine/assign, and the statistics' own in lib/trade_stats)
compares the converted price all the same. A trade at the strike is no proof of
a delivery: another trade can stand there, and the delivery be in no row of the
account (the export ends before it, or it is in another account or under
another symbol). Each rule that took the strike in its own currency for a
pairing moved a premium off a sale the books had right. So that price has one
reader, the Canadian check of assignments (engine/ca/assign_reading), which
says where it gives another figure and moves none."""
from __future__ import annotations

import functools
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, NamedTuple, Optional, Set, Tuple, Union

from taxjson.lib.option_symbols import is_option_symbol
from taxjson.lib.row_types import is_opening_row
from taxjson.model import money as M


Price = Union[float, Decimal]


class Made(NamedTuple):
    """The currencies of a row: the books' (`currency`) and the trade's own
    ('' when the row was never converted), and the rate that took its amounts
    from the second to the first (0.0: not recorded)."""
    currency: str
    trade_currency: str
    rate: float

    @property
    def own(self) -> str:
        """The currency the trade was made in."""
        return self.trade_currency or self.currency

    def before(self, price: Price) -> Price:
        """A price of the row's before the conversion (as it stands where no
        rate is recorded)."""
        if not self.trade_currency or self.rate <= 0:
            return price
        out: float = M.units(M.of(price) / M.of(self.rate), 8)
        return out


def _code(value: Any) -> str:
    """A currency code as lib/exchange_rates `norm_currency` reads one."""
    return str(value or '').strip().upper()


def _getter(row: Any) -> Callable[..., Any]:
    return row.get if isinstance(row, dict) else functools.partial(getattr, row)


def made(row: Any) -> Made:
    """A row's `Made`: a TaxTransaction's or a book row's (a dict)."""
    get = _getter(row)
    return Made(_code(get('currency', '')), _code(get('trade_currency', '')),
                float(get('trade_rate', 0.0) or 0.0))


class StrikeCurrencies:
    """The currency of each option's strike in a book of rows (`of`): the one
    the contract's own trades in the account were made in. Not the symbol's: a
    listing pooled under another line (a ticker.map TOBASE) renames its options
    too, and a C$20 strike then ends in `.US`. The assignment row's, which
    carries no money and may be labelled in another, only where the account
    has no trade of the contract, or trades of it in several currencies (an
    OPENING line's cost, in the currency you wrote it in, is no trade)."""

    def __init__(self, rows: Iterable[Any]) -> None:
        self._traded: Dict[Tuple[str, str], Set[str]] = {}
        for row in rows:
            self.see(row)

    def see(self, row: Any) -> None:
        get = _getter(row)
        sym = str(get('symbol', '') or '')
        if get('action', '') == 'BUYSELL' and is_option_symbol(sym) and not is_opening_row(row):
            own = made(row).own
            if own:
                self._traded.setdefault((str(get('account', '') or ''), sym), set()).add(own)

    def of(self, option: Any) -> str:
        """The currency of the strike of an assignment row's option ('': the
        books do not say)."""
        get = _getter(option)
        traded = self._traded.get((str(get('account', '') or ''),
                                   str(get('symbol', '') or '')), set())
        return next(iter(traded)) if len(traded) == 1 else made(option).own


@functools.lru_cache(maxsize=1 << 16)
def strike_price(price: Price, leg: Made, cur: str) -> Optional[Price]:
    """The price of a share row, in the books' currency, in the currency `cur`
    of an option's strike (`StrikeCurrencies`); None when the books cannot say
    it: a row settled in another currency than the strike's, the books not in
    the strike's either (a US-dollar option's shares settled in Canadian
    dollars, in Canadian books: no rate for the row is recorded).

    A row made in the strike's currency has its own price, before the
    conversion; else a strike in the books' currency has the row's converted
    price, at the rate of the row's own day. A row with no currency is compared
    as it stands."""
    if not leg.own or not cur:
        return price
    if leg.own == cur:
        return leg.before(price)
    return price if cur == leg.currency else None


def at_strike(price: Optional[Price], strike: Optional[float]) -> bool:
    """Is a price (`strike_price`'s) the strike, within half a cent?"""
    return bool(price is not None and strike and strike > 0
                and abs(M.of(price) - M.of(strike)) <= M.of(max(0.005, 1e-6 * strike)))
