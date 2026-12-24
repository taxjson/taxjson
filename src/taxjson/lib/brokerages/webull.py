from taxjson.lib.stage_msg import emit_line
from collections import Counter
import contextlib
import csv
from dataclasses import dataclass, field
import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from taxjson.parsers.protocol import Outcome, builds
from taxjson.lib.brokerages.base import (BaseBrokerage, BrokerageParseError,
                                         ticker_map_joins,
                                         answered_rename_note,
                                         declared_rename_where,
                                         OPTION_STRIKE_RE, carried_text, parse_strict_number,
                                         read_broker_text, unbooked_text,
                                         refuse_pasted_overlap,
                                         shown_name, zero_units_refusal)
from taxjson.lib.option_symbols import is_option_symbol, parse_option_expiry
from taxjson.parsers.toolbox.assets import QTY_ZERO
from taxjson.parsers.toolbox.money import implied_commission_bounds
from taxjson.parsers.toolbox.masking import mask_id
from taxjson.model import money as M


# Webull's option descriptions run the ticker directly into the date with
# no separator: "CALL ABCD02/19/27 45". The base regex requires whitespace
# between the two — override it here.
_WEBULL_OPTION_RE = re.compile(
    r'(CALL|PUT)\s+([A-Z.\d]+?)\s*(\d{2}/\d{2}/\d{2})\s+'
    + OPTION_STRIKE_RE, re.IGNORECASE
)


# First cells a cut-short data row can start with ('C' .. 'USD').
_CURRENCY_PREFIXES = frozenset({'U', 'US', 'USD', 'C', 'CA', 'CAD'})


def _mask(acct: str) -> str:
    """A broker account id as a message prints it (the parsers' rule)."""
    return mask_id(acct)


def _deliverable_size(opt, rows) -> float:
    """Shares one contract of the option row `opt` delivers: the
    ticker.map `MULT` line for it (or its root), else the size a priced
    row of the same option showed (a mini's 10), else the standard 100
    (B10)."""
    from taxjson.lib.option_symbols import parse_option_underlying
    from taxjson.lib.markets import option_contract_size
    sym = str(opt.get('symbol') or '')
    und = parse_option_underlying(sym) or ''
    m = option_contract_size(sym, und)
    if m:
        return float(m)
    for t in rows:
        if t.get('symbol') == sym and float(t.get('multiplier') or 0) > 0:
            return float(t['multiplier'])
    return float(BaseBrokerage.OPTION_MULTIPLIER)


class _WbRow:
    """A row of the export as `read` yields it: its cells (the csv row),
    its line and the file's shown name (`where` names the row from them);
    what `classify` learned for `build` (its currency, its date cell, its
    action)."""
    __slots__ = ("cells", "line", "shown", "currency", "date_raw", "action_raw")

    def __init__(self, cells: List[str], line: int, shown: str):
        self.cells, self.line, self.shown = cells, line, shown
        self.currency = self.date_raw = self.action_raw = None

    @property
    def where(self) -> str:
        return f"{self.shown} line {self.line}"


@dataclass
class _WbParse:
    """What `read` hands the loop and the finish of one export: the file
    and its shown name, the Trading Summary header's index (None: no
    header, no rows), the account the preamble names (`named`: the one
    every row is booked under, the first preamble's), the columns and the
    header's width, the pasted segments (a statement preamble starts one)
    and which segment each trade is in, the data rows counted, the
    security carried across continuation rows, the non-trade actions
    skipped (for the warning after the loop). Released by `release`
    whatever happened."""
    path: Path
    shown: str
    header_index: Optional[int] = None
    account: str = ""
    named: str = ""
    cols: Dict[str, int] = field(default_factory=dict)
    width: int = 0
    segs: List[tuple] = field(default_factory=list)
    seg_of: List[int] = field(default_factory=list)
    data_rows: int = 0
    current_symbol: str = ""
    current_is_under: bool = False
    current_description: str = ""
    current_type: str = ""
    skipped_actions: Dict[str, List[tuple]] = field(default_factory=dict)



# A trade row's Type Code -> the kind of security it names: the codes the
# Trading Summaries (and this repository's fixtures and examples) use. A
# code's kind is checked against the Security Description
# (`_check_type_code`); a code that is not here is refused there, never
# read as either kind.
_TYPE_KINDS = {
    'OPC': 'option', 'OPP': 'option',
    'SHS': 'shares', 'STK': 'shares', 'EQ': 'shares',
}
_TYPE_CODES_SHOWN = (
    "options: " + ", ".join(sorted(k for k, v in _TYPE_KINDS.items()
                                   if v == 'option'))
    + "; shares: " + ", ".join(sorted(k for k, v in _TYPE_KINDS.items()
                                      if v == 'shares')))


class WebullBrokerage(BaseBrokerage):
    _wb: Optional["_WbParse"] = None    # the parse's state, None between parses

    def __init__(self, *, pool_hints: bool = True) -> None:
        """`pool_hints`: the folder's sibling exports are pooled for the
        hints of the file parsed; a sibling read for that pool is made
        with it off (`_sibling(pool_hints=False)`) and reads its rows alone."""
        super().__init__()
        self._pool_hints = pool_hints

    DEFAULT_ACCOUNT = "WB"
    # Webull's CSVs only carry USD/CAD positions (a trade row in any
    # other currency is refused before it is suffixed): the shared
    # currency -> suffix table, with no silent '.US' fallback.

    def _option_description_patterns(self):
        return (_WEBULL_OPTION_RE,)

    def _sibling(self, **kw) -> "WebullBrokerage":
        """A Webull parser configured as this one (the settings and the
        account context `configure` was given; an unconfigured parser, a
        test's, makes an unconfigured sibling; no sibling finder: read with `pool_hints` off, it reads
        no siblings of its own), for reading a sibling export of the folder for
        hints; `kw` goes to the constructor. The caller runs `parse_rows` on
        it and releases it. Webull's alone (TJ-2321: no hook on the template
        without two users); through `configure`, the one path (TJ-2416)."""
        other = type(self)(**kw)
        if self._settings is not None:
            other.configure(self._settings, account_context=self.account_context)
        return other

    def statement_accounts(self) -> set:
        """The broker account the last parsed export names in its
        preamble ('Account Number / Numéro de compte'); empty when it
        names none. Cross-file dedup tells two Webull accounts' identical
        rows apart by it (audit A2-0286)."""
        return set(getattr(self, '_accounts', None) or ())

    def read(self, path: Path):
        """The export decoded and its Trading Summary header found (none:
        no rows), the account named in the preamble, the columns resolved;
        what the later phases need as `_wb`. The rows are a generator
        (`_rows`), so each row's checks come in file order with its
        classification and build, as the one loop had them."""
        self._accounts = set()
        st = self._wb = _WbParse(path, shown_name(path))
        content = read_broker_text(path)
        lines = content.splitlines()
        header_index = self._find_header(lines)
        if header_index == -1:
            # Not a Trading Summary: no row accounting for it (`_rows_seen`
            # None), so taxjson-brokerage warns about the file as before
            # instead of taking it for an export with no activity.
            self._rows_seen = None
            return []
        st.header_index = header_index
        account = self._preamble_account(lines[:header_index])
        self._last_accounts = {account} if account else set()
        self._accounts = set(self._last_accounts)
        st.account = st.named = account
        reader = csv.reader(io.StringIO("\n".join(lines[header_index:])))
        header_row = next(reader, [])           # the header record, consumed here
        st.cols = self._resolve_columns(header_row, path)
        st.width = len(header_row)
        st.segs = [(header_index + 1, [])]
        return self._rows(reader, header_index)

    def _rows(self, reader, header_index: int):
        """The export's rows after the header, each with its line; a line
        with no cell worth a row dropped (counted nowhere, as before)."""
        shown = self._wb.shown
        for row in reader:
            if not any(c.strip() for c in row):     # blank, or separators alone
                continue
            yield _WbRow(row, header_index + reader.line_num, shown)

    def _cell(self, row, key: str) -> str:
        j = self._wb.cols.get(key)
        return row[j].strip() if j is not None and j < len(row) else ""

    def classify(self, r) -> Outcome:
        """A statement preamble's Account Number line (a segment boundary;
        a second account refused), a row cut short refused, a short line a
        non-event; the row's currency, date and action read, the action
        first (backlog TJ-5670): a trade in a currency other than USD or
        CAD refused; the header repeated on a page or a preamble, footer,
        total or page line (`_label_line`: the header's labels, or no date
        and no symbol) a non-event; any other action a reported
        skip, kept for the warning after the loop, whatever its currency
        (UNBOOKED when it carries a quantity or an amount; a blank action
        with trade cells refused); else a trade."""
        st = self._wb
        row = r.cells
        where = r.where
        if row[0].strip().lower().startswith('account number'):
            st.segs.append((r.line, []))
            other = self._account_in_cells(row)
            if st.named and other and other.upper() != st.named.upper():
                raise BrokerageParseError(
                    f"{where}: this statement preamble names account "
                    f"{_mask(other)}, a different account from the "
                    f"{_mask(st.named)} named above — two accounts' "
                    f"downloads pasted into one file, and every row "
                    f"would be booked under the first one. Save each "
                    f"account's download as its own file.")
            st.named = st.named or other
        if (len(row) < st.width and any(c.strip() for c in row)
                and row[0].strip().upper() in _CURRENCY_PREFIXES):
            raise BrokerageParseError(
                f"{where}: a row starting {','.join(row)[:40]!r} has "
                f"{len(row)} cell(s) but the header has {st.width} — the "
                f"row is cut short (an export that stopped early?). "
                f"Re-download the file; refusing to drop the row.")
        if len(row) < 3:
            return Outcome.nonevent("short line (a preamble or an account line)")
        currency = r.currency = self._cell(row, 'currency').upper()
        r.date_raw = self._cell(row, 'date')
        action_raw = r.action_raw = self._cell(row, 'action').upper()
        is_trade = action_raw in ('BUY', 'SELL')
        if currency not in ('USD', 'CAD'):
            if is_trade:
                raise BrokerageParseError(
                    f"{where}: {action_raw} row has currency "
                    f"{currency!r} — Webull Trading Summaries carry "
                    f"USD or CAD; refusing to drop the trade. Fix "
                    f"the cell (a continuation row repeats its "
                    f"security's currency).")
            # Repeated page headers, the preamble, a footer, a total or a
            # page line: told by their cells, never by the currency alone
            # (what the currency cell holds, a label or `EURO` or `US$`,
            # decides nothing). A row of another action with a blank or a
            # third currency fell here whatever money it carried, a
            # non-event in the files only (TJ-5670): a row with a date, a
            # symbol or an action code goes on to the branches below.
            why = self._label_line(row, action_raw)
            if why:
                return Outcome.nonevent("repeated page header or preamble row",
                                        money_ok=why)
        if not is_trade:
            if action_raw:
                # (its key: the UNBOOKED line names the row by it, TJ-5652)
                st.skipped_actions.setdefault(action_raw, []).append(
                    (self._cell(row, 'date'), self._cell(row, 'symbol').lstrip('@'),
                     self._cell(row, 'quantity'), self._cell(row, 'proceeds'),
                     self.unbooked_key(st.path, r.line, row)))
                return Outcome.reported(f"action {action_raw}")
            held = [f"{k} {self._cell(row, k)}" for k in (
                'date', 'quantity', 'price', 'proceeds') if self._cell(row, k)]
            if held:
                # (each cell that makes it a trade's row, named: the
                # message said "date -, quantity -, proceeds -" for a row
                # whose price cell alone was filled)
                raise BrokerageParseError(
                    f"{where}: a row with a blank Action Code carries "
                    f"trade cells ({', '.join(held)}) — "
                    f"refusing to drop the trade or guess BUY/SELL. "
                    f"Restore the Action Code from the original "
                    f"export.")
            return Outcome.nonevent("row with no action code")
        return Outcome.build()

    def _label_line(self, row, action_raw: str) -> str:
        """Why a row that is no USD or CAD row carries no figure, '' when
        it may: the header repeated on a page (its cells are the header's
        labels, `label_hits`); or a line with no date and no symbol and no
        action code (a preamble line, `Account Number / ...:` with the
        account under a trade column, a footer, a `TOTAL` of the rows
        above), or with text in the action cell that is no code (`Page
        2`) and no quantity or proceeds. A security's row has a date or a
        symbol; an action code with neither is the action's branch's."""
        if set(self._REQUIRED) <= set(self.label_hits(row)):
            return "the header's labels repeated on a page: text, not amounts"
        if self._cell(row, 'date') or self._cell(row, 'symbol'):
            return ""
        if not action_raw:
            return ("no date, no symbol and no action code: a preamble, footer, "
                    "total or page line of the statement, not a security's row")
        if not re.fullmatch(r'[A-Z]{1,6}', action_raw) and not carried_text((
                ("quantity", self._cell(row, 'quantity'), True),
                ("proceeds", self._cell(row, 'proceeds'), False))):
            return ("no date and no symbol, text that is no action code and no "
                    "quantity or proceeds: a page or label line")
        return ""

    def money_of(self, r) -> str:
        """What the row carries (the template's money rule, TJ-5668): its
        quantity or its proceeds, after its date, action code and symbol;
        '' for a short line (a preamble or an account line has no such
        cells)."""
        row = r.cells
        if len(row) < 3:
            return ""
        carried = carried_text((("quantity", self._cell(row, 'quantity'), True),
                                ("proceeds", self._cell(row, 'proceeds'), False)))
        if not carried:
            return ""
        facts = " ".join(x for x in (
            self._cell(row, 'date'), self._cell(row, 'action').upper(),
            self._cell(row, 'symbol').lstrip('@')) if x)
        return f"{facts or '?'} {carried}"

    def _check_type_code(self, where: str, action_raw: str,
                         is_contract: bool) -> None:
        """A trade row's Type Code against its Security Description
        (`is_contract`: the description reads as an option contract).
        The code decides the security type when it is there (audit
        S065-17): an OPC row whose description is not a readable contract
        was booked as 1 SHARE of the underlying, and an SHS row whose
        description happened to parse as a contract as 100 x the shares.
        Every code the summaries use is read as its kind first
        (`_TYPE_KINDS`: the guard knew OPC and SHS alone, so an OPP put or
        an STK or EQ share row passed it unchecked), and a code that is
        none of them is refused: the row's kind is then unknown (TJ-2388,
        TJ-5022). A blank code is read by the description alone."""
        st = self._wb
        code = st.current_type
        kind = _TYPE_KINDS.get(code, '')
        if code and not kind:
            raise BrokerageParseError(
                f"{where}: {action_raw} row has Type Code {code!r}, not "
                f"one this parser knows ({_TYPE_CODES_SHOWN}) — refusing "
                f"to guess whether the row is shares or an option. "
                f"Delete the row and enter the trade as a .tt BUYSELL "
                f"line, and please report the code {code!r} (a made-up "
                f"row with it is enough) so it can be read; if the cell "
                f"is a typo, correct it from the statement.")
        if kind == 'option' and not is_contract:
            raise BrokerageParseError(
                f"{where}: {action_raw} row has Type Code {code} (an "
                f"option) but its Security Description "
                f"{st.current_description!r} is not a readable contract "
                f"(CALL/PUT ROOT MM/DD/YY STRIKE) — refusing to book "
                f"it as shares.")
        if kind == 'shares' and is_contract:
            raise BrokerageParseError(
                f"{where}: {action_raw} row has Type Code {code} "
                f"(shares) but its Security Description "
                f"{st.current_description!r} reads as an option "
                f"contract — refusing to guess which it is.")

    @builds("trade", "expiry")
    def build(self, r) -> List[Dict[str, Any]]:
        """A BUY / SELL row: its facts (`_trade_facts`: the date, the net
        amount, the price, the quantity and its cell), then the option
        read from the security description (the Type Code checked against
        it), the symbol, an expiry (an option at $0), the money checked,
        the trade date from the settlement, the row (an expiry kept for the
        template's clamp; the segment it is in, for the order)."""
        st = self._wb
        date_str, net_amount, price, qty, qty_raw = self._trade_facts(r)
        where, action_raw, currency = r.where, r.action_raw, r.currency
        account = st.account
        opt = self.parse_option_from_description(st.current_description)
        self._check_type_code(where, action_raw, bool(opt))
        under_sym = ''
        if opt:
            symbol = self.format_occ_symbol(
                opt['right'], opt['base'], opt['expiry'], opt['strike'],
                where=where)
            is_option = True
            # The row's own Symbol column (`@ZZS`) names the
            # underlying; the description root can differ (an
            # adjusted contract's `ZZS1`) — audit S066-02.
            if st.current_is_under:
                under_sym = self.apply_currency_suffix(
                    st.current_symbol, currency)
        else:
            symbol = st.current_symbol
            is_option = False
        symbol = self.apply_currency_suffix(symbol, currency)

        # Webull's CSV Date column IS the SETTLEMENT date (user-verified
        # against real Webull statements) — keep it as date_settle
        # verbatim, and BACK-compute the trade date (options T+1;
        # equities T+2 pre-cutover, T+1 after). The trade date feeds the
        # trade-basis consumers: the US engine's year attribution, FIFO
        # acquisition order, and the §1091 window. (An earlier fix
        # wrongly assumed the CSV date was the TRADE date and added the
        # settlement lag ON TOP of an already-settled date.)
        # EXCEPT an option expiry row (no price, no proceeds): its
        # Date is the EXPIRY date itself — there is no settlement
        # cycle to walk back. Shifting it a business day earlier
        # made a 0DTE long that expired worthless close BEFORE the
        # buy that opened it: a phantom $0 short WRITE. Kept on the
        # expiry date, stamped at the close (after every same-day
        # 09:30 trade), and the same-day opening trade's settle is
        # clamped to the expiry (clamp_settlement_to_expiry below).
        is_expiry = (is_option and abs(price) < 1e-9
                     and abs(net_amount) < 1e-9)
        if (not is_option and abs(price) < 1e-9
                and abs(net_amount) < 1e-9):
            # Shares at no price and no cash: a row whose Price and
            # Proceeds were cut (a spreadsheet re-save pads the
            # cells back), or a transfer/journal row — booking it
            # put the shares in at $0 or took the sale's proceeds
            # to $0 at rc 0 (audit A2-0102 / A2-0619). The generic
            # importer refuses the same row.
            raise BrokerageParseError(
                f"{where}: {action_raw} {qty_raw} {st.current_symbol} has "
                f"no Price and no Proceeds — a share trade at $0 is a "
                f"cut row or a transfer, not a trade; refusing to book "
                f"it at $0. Fix the cells, or enter a transfer as a "
                f".tt line.")
        if not is_option and abs(price) < 1e-9:
            # Shares at Price 0 carrying Proceeds: booked unchecked
            # (the money check needs a price), at price 0 (TJ-4501).
            raise BrokerageParseError(
                f"{where}: {action_raw} {qty_raw} {symbol} at "
                f"Price 0 with Proceeds {M.shown(net_amount, 2):,.2f} — a "
                f"share trade at Price 0 carrying cash: the Price cell is "
                f"cut or the columns are shifted; refusing to book it. "
                f"Fill the Price from the statement (the row is then "
                f"checked against its Proceeds), or delete the row and "
                f"enter the trade as a .tt line.")
        # The export never states a contract's size: 100 is assumed
        # unless only a mini's 10 fits the Proceeds (B10).
        opt_mult, size_basis = None, ''
        if is_option and not is_expiry and abs(price) > 1e-9:
            opt_mult, size_basis = self.option_row_multiplier(
                symbol, lambda m: not self._trade_money_problem(
                    where, action_raw, qty, price, net_amount, True, m))
        if not is_expiry and abs(price) > 1e-9:
            self._check_trade_money(where, action_raw, qty, price,
                                    net_amount, is_option,
                                    mult=opt_mult)
        if is_expiry:
            trade_date, row_time = date_str, '16:00:00'
        else:
            trade_date = self.trade_date_from_settlement(
                date_str, currency, is_option, "%Y-%m-%d")
            row_time = '09:30:00'
        _tx = {
            'action': 'BUYSELL',
            'date': trade_date,
            'time': row_time,
            'date_settle': date_str,
            'symbol': symbol,
            'quantity': qty,
            'currency': currency,
            'price': price,
            'fee': self.back_compute_fee(qty, price, net_amount, is_option,
                                         multiplier=opt_mult),
            'net_amount': net_amount,
            'gross_amount': self.theoretical_gross(qty, price, is_option,
                                                   multiplier=opt_mult),
            'account': self.DEFAULT_ACCOUNT,
            'description': st.current_description,
            '_where': where,
        }
        if size_basis == 'derived':
            _tx['multiplier'] = opt_mult
            _tx['contract_size_basis'] = size_basis
        if account:
            # The broker account the export names (cross-file dedup
            # keeps two accounts' identical rows apart: A2-0286).
            _tx['broker_account'] = account
        if under_sym:
            _tx['_under'] = under_sym
        # The row's line, for the schema check (backlog TJ-0124).
        st.seg_of.append(len(st.segs) - 1)
        if is_expiry:
            self._expiries.append(_tx)
        return [_tx]

    def _trade_facts(self, r) -> tuple:
        """A trade row's cells read and checked: the date, a cell spanning
        lines refused, the row counted and kept in its segment, the width
        checked, the security carried from the row that named it (a
        continuation row repeats its security), the date parsed, the
        quantity, the price, the signed proceeds, the net amount."""
        st = self._wb
        where, date_raw, action_raw = r.where, r.date_raw, r.action_raw
        row = r.cells
        width = st.width
        if not date_raw:
            # A dated trade row with its Date cut off was reported as
            # an 'unhandled action' and dropped (audit R1-97).
            raise BrokerageParseError(
                f"{where}: {action_raw} row has a blank Date — "
                f"refusing to drop the trade or guess its date.")
        if any('\n' in c or '\r' in c for c in row):
            # Real exports put line breaks only in the bilingual
            # header cells. One inside a data row is a quoted cell
            # that never closed and swallowed the following rows
            # (audit S066-04).
            raise BrokerageParseError(
                f"{where}: {action_raw} row has a cell spanning "
                f"several lines — an unescaped quote (\") in a "
                f"Description swallowed the rows after it. Fix the "
                f"quote in the CSV.")

        st.data_rows += 1
        st.segs[-1][1].append((r.line,
                            tuple(c.strip() for c in row)))
        if len(row) != width:
            # A row wider or narrower than its header (a 2025-layout
            # row under the 9-column 2024 header, a hand edit) reads
            # every cell after the gap from the wrong column: the
            # Proceeds of a priced sale came back blank -> $0
            # (audit R1-91).
            raise BrokerageParseError(
                f"{where}: {action_raw} row has {len(row)} cells but "
                f"the header has {width} — misaligned columns "
                f"(two export layouts mixed in one file, a hand "
                f"edit, or a row cut short); refusing to read "
                f"Proceeds from the wrong column.")
        symbol_raw = self._cell(row, 'symbol')
        description_raw = self._cell(row, 'description')
        qty_raw = self._cell(row, 'quantity')
        price_raw = self._cell(row, 'price')
        proceeds_raw = self._cell(row, 'proceeds')

        if symbol_raw:
            _new_symbol = symbol_raw.lstrip('@')
            if _new_symbol != st.current_symbol:
                # Description carry-over is for CONTINUATION fills
                # of the SAME security. A new symbol with a blank
                # Description cell must not inherit the previous
                # security's text — an equity row after an option
                # row would re-parse as that option (KNOWN_ISSUES
                # "Webull blank-Description carry-over").
                st.current_description = ""
                st.current_type = ""
            st.current_symbol = _new_symbol
            # `@ROOT` is how Webull names an option row's
            # underlying; any other Symbol cell is not one.
            st.current_is_under = symbol_raw.startswith('@')
        if description_raw:
            st.current_description = description_raw
        # Type Code (`_TYPE_KINDS`: OPC / OPP an option, SHS / STK / EQ
        # shares), carried over blank continuation rows like the
        # description.
        type_raw = self._cell(row, 'type').upper()
        if type_raw:
            st.current_type = type_raw

        dt = self.parse_date(date_raw, "%d-%m-%Y", "%Y-%m-%d")
        if dt is None:
            # Passed through verbatim before, as both date and
            # settle date, with only a schema warning (audit
            # A2-0618).
            raise BrokerageParseError(
                f"{where}: {action_raw} row has Date {date_raw!r} — "
                f"not DD-MM-YYYY (Webull's format) or YYYY-MM-DD; "
                f"refusing to guess the date.")
        date_str = dt.strftime("%Y-%m-%d")

        # Strict parses named by file line (audit R1-91): a blank,
        # garbage ('N/A') or decimal-comma cell is an error, never a
        # silent 0. Price and Proceeds may be blank only together —
        # an option expiry row. A priced trade with no Proceeds used
        # to book $0 (the back-computed fee then absorbed the whole
        # gross, so even --strict passed).
        qty = parse_strict_number(qty_raw, field='Quantity',
                                  where=where)
        if qty is None or abs(qty) < QTY_ZERO:
            # A trade of no units, with cash or without: the run's schema
            # check stopped the account, naming no row (TJ-4502, TJ-4505).
            raise zero_units_refusal(where, action_raw, qty_raw)
        price = parse_strict_number(price_raw, field='Price',
                                    where=where, allow_blank=True,
                                    blank=0.0)
        if abs(price) > 1e-9 and not proceeds_raw:
            raise BrokerageParseError(
                f"{where}: {action_raw} {qty_raw} @ {price_raw} has a "
                f"blank Proceeds cell — a priced trade must carry its "
                f"cash; refusing to book it at $0.")
        # Webull prints a buy's proceeds in accounting parentheses
        # ("(1,234.56)"), read as NEGATIVE: cash out. A buy's cost is  # pii-ok
        # booked as a magnitude (direction lives in the quantity
        # sign; an unparenthesised buy amount reads the same). A
        # SALE keeps its sign: a debit there is a close whose
        # commission exceeded the gross (a $0.00 option close with
        # a fee) — negative proceeds, which abs() used to book as
        # cash RECEIVED (audit R1-100).
        _signed = parse_strict_number(
            proceeds_raw, field='Proceeds', where=where,
            allow_blank=True, blank=0.0)
        if action_raw == 'BUY' and qty < 0 and _signed > 0:
            # The quantity AND the cash say SALE under a BUY label
            # (re-audit A2-0287): it was booked as a purchase, also
            # under --strict. Refused, as the generic importer does.
            raise BrokerageParseError(
                f"{where}: a BUY row with a NEGATIVE Quantity "
                f"{qty_raw} and cash IN (Proceeds {proceeds_raw}) — "
                f"both say sale; refusing to guess.")
        if action_raw == 'BUY' and qty < 0 and abs(_signed or 0.0) < 1e-9:
            # With no cash to tell, the sign was dropped: a $0 BUY of -1
            # was booked as a buy of 1 (TJ-4502).
            raise BrokerageParseError(
                f"{where}: a BUY row with a NEGATIVE Quantity {qty_raw} "
                f"and no cash — the action says purchase, the quantity "
                f"says sale; refusing to guess. Correct the Quantity's "
                f"sign or the Action Code from the statement.")
        net_amount = abs(_signed) if action_raw == 'BUY' else _signed
        qty = self.signed_quantity(qty, action_is_sell=(action_raw == 'SELL'))
        return date_str, net_amount, price, qty, qty_raw

    def _file_rows(self, transactions: List[Dict[str, Any]], path: Path
                   ) -> List[Dict[str, Any]]:
        """This file's rows after the loop (nothing for an export with no
        Trading Summary header): the pasted segments' shared rows refused,
        the row accounting checked (every dated BUY / SELL row one
        transaction), each newest-first segment put oldest first (before
        the template's fill marks, as the one parse had it)."""
        st = self._wb
        if st.header_index is None:
            return []
        refuse_pasted_overlap(st.shown, st.segs,
                              "the statement preamble (Account Number)")
        if len(transactions) != st.data_rows:
            # Row accounting: every dated BUY/SELL data row becomes one
            # transaction. A mismatch means a row was dropped or split.
            raise BrokerageParseError(
                f"{path}: Webull row accounting failed — {st.data_rows} "
                f"BUY/SELL rows but {len(transactions)} transactions")
        transactions = self._oldest_first(transactions, st.seg_of)
        return transactions

    @builds("assign")
    def finish(self, transactions: List[Dict[str, Any]], path: Path
               ) -> List[Dict[str, Any]]:
        """This file's rows (`_file_rows`); then, for the file parsed and
        not for a sibling read for hints (`pool_hints`), the folder's
        sibling exports pooled for the assignment pairing, the zero-close
        check and the ticker-change hint, and the skipped actions warned
        about."""
        st = self._wb
        transactions = self._file_rows(transactions, path)
        if st.header_index is None or not self._pool_hints:
            return transactions
        expiries = self._expiries
        pool, pool_exp = list(transactions), list(expiries)
        pooled = Counter(self._row_key(t) for t in transactions)
        for sib in self._sibling_exports(path):
            _sib = self._sibling(pool_hints=False)
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    sp = _sib.parse_rows(sib)
                exp_ids = {id(t) for t in _sib._expiries}
            except (ValueError, OSError, UnicodeDecodeError):
                continue        # reported when that file is parsed
            finally:
                _sib.release()                      # whatever it read, or failed to
            if sp:
                before, seen = Counter(pooled), Counter()
                for t in sp:
                    k = self._row_key(t)
                    seen[k] += 1
                    if seen[k] <= before[k]:
                        continue        # already pooled from another file
                    pooled[k] += 1
                    pool.append(t)
                    if id(t) in exp_ids:
                        pool_exp.append(t)
        self._mark_assignments(pool, pool_exp, own=transactions,
                               source=path.name)
        self._check_zero_closes(pool, expiries, path.name)
        # The settlement clamp is the template's, after this finish:
        # the ticker-change hint reads no settle date.
        self._warn_ticker_changes(pool, path.name, own=transactions)
        for t in pool:
            t.pop('_under', None)
            t.pop('_where', None)
        skipped_actions = st.skipped_actions
        if skipped_actions:
            detail = ", ".join(f"{len(v)}× {a}" for a, v in
                               sorted(skipped_actions.items()))
            # Expiry and exercise/assignment ARE booked (from the $0
            # BUY/SELL rows); only these other action codes are not
            # (audit S065-22). A skipped row that moves shares or cash
            # is UNBOOKED — the channel `tjs run` echoes to the
            # console and `--strict` refuses, as every other parser
            # uses (audit A2-0285 / A2-0288 / A2-0289 / A2-1069).
            emit_line(f"warning: Webull parser books only BUY/SELL rows — "
                f"skipped {sum(len(v) for v in skipped_actions.values())} "
                f"row(s) with other action codes ({detail}); those "
                f"events (a dividend, a transfer) are NOT booked. Enter "
                f"any that matter via a .tt file, and check no position "
                f"is left holding shares it no longer has.")
            said = False
            for code, rows in sorted(skipped_actions.items()):
                for day, sym, qty, amount, key in rows:
                    if not (qty or amount):
                        continue
                    what = ", ".join(x for x in (
                        f"quantity {qty}" if qty else "",
                        f"amount {amount}" if amount else "") if x)
                    # The row's date, code, symbol and amounts first, what
                    # to do once per file (TJ-5663).
                    emit_line(unbooked_text(key, f"{day or '?'} {code} "
                          f"{sym or '-'} ({what}): a Webull row of an action "
                          f"code the parser does not book — NOT booked."))
                    said = True
            if said:
                self.say_unbooked_advice(
                    path, "if a row of another action code matters, "
                          "enter it as a .tt line: a dividend as "
                          "DIVIDEND; shares transferred in as a BUYSELL "
                          "dated the original purchase, at its cost (a "
                          ".tt TRANSFER is refused in a taxable account).")
        return transactions

    def release(self) -> None:
        self._wb = None                 # the export's segments and rows released

    @staticmethod
    def _row_key(t: Dict[str, Any]) -> tuple:
        """A parsed row's content, without its file position (the
        `_where` line): the same trade in two overlapping exports has
        one key."""
        return tuple(sorted((k, repr(v)) for k, v in t.items()
                            if not k.startswith('_')))

    def _sibling_exports(self, path: Path) -> List[Path]:
        """The other Webull exports in the same folder — the CSVs `tjs
        run` reads as Webull (content first, the caller's finder:
        `sibling_finder`, lib/brokerages/detect), not only those named
        wb_*/*webull*; none on a bare parse."""
        return self._same_broker_siblings(
            Path(path), 'webull',
            by_name=lambda n: n.startswith('wb_') or 'webull' in n)


    def _oldest_first(self, transactions, segments=None):
        """The rows in replay order. Webull groups its rows by security
        and prints no clock time, so rows at one date keep the order the
        parser emits them (tax-logic CA-DATE-14 / US-DATE-13). A
        newest-first export is read bottom-up: each security group whose
        dates never increase is reversed, and a group with one date
        follows its download's other groups when they all agree (audit
        A2-1068). `segments` gives each row's download (statement
        preamble) when one account's downloads are pasted into one file:
        each is read in its own direction, a download whose groups show
        none following the file's other downloads (backlog TJ-0376)."""
        segs = list(segments) if segments else [0] * len(transactions)
        groups: Dict[tuple, List[int]] = {}
        for i, t in enumerate(transactions):
            groups.setdefault((segs[i], t['symbol']), []).append(i)
        verdict: Dict[tuple, bool] = {}
        for key, idx in groups.items():
            ds = [transactions[i]['date_settle'] for i in idx]
            if len(set(ds)) > 1:
                verdict[key] = self.newest_first(ds)
        seen: Dict[int, set] = {}
        for (seg, _sym), v in verdict.items():
            seen.setdefault(seg, set()).add(v)
        file_default = set(verdict.values()) == {True}
        out = list(transactions)
        for key, idx in groups.items():
            default = (seen[key[0]] == {True} if key[0] in seen
                       else file_default)
            if verdict.get(key, default):
                for i, t in zip(idx, [transactions[i] for i in idx][::-1]):
                    out[i] = t
        return out

    @staticmethod
    def _account_in_cells(cells) -> str:
        """The account id an 'Account Number / Numéro de compte:,,,<id>,'
        or 'Account Number: <id>' row names, or ''."""
        if not cells or not cells[0].strip().lower().startswith(
                'account number'):
            return ''
        head, _, rest = cells[0].partition(':')
        for c in [rest] + list(cells[1:]):
            c = c.strip()
            if c:
                return c
        return ''

    @classmethod
    def _preamble_account(cls, lines) -> str:
        """The broker account id the preamble names, or ''."""
        for line in lines:
            acct = cls._account_in_cells(next(csv.reader([line]), []))
            if acct:
                return acct
        return ''

    def _check_trade_money(self, where, action, qty, price, net,
                           is_option, mult=None) -> None:
        """Fail-closed identity for a priced trade (audit S023-19, the
        RBC check's twin). The Trading Summary has no commission column:
        the gap between Proceeds and |qty| x Price x multiplier IS the
        commission, so it must be a charge (a buy costs at least its
        gross, a sale nets at most it) of commission size. A Proceeds
        cell off by a factor (a shifted or mislabelled column) used to
        book with only a schema warning; Questrade, IB and RBC refuse
        it. Real Webull commissions are a few dollars."""
        msg = self._trade_money_problem(where, action, qty, price, net,
                                        is_option, mult)
        if msg:
            raise BrokerageParseError(msg)

    def _trade_money_problem(self, where, action, qty, price, net,
                             is_option, mult=None) -> str:
        """The _check_trade_money finding for contract size `mult`
        (default: 100 for an option), '' when the row fits."""
        if mult is None:
            mult = self.OPTION_MULTIPLIER if is_option else 1
        gross = abs(qty) * abs(price) * mult
        fee = (gross - net) if action == 'SELL' else (net - gross)
        low, high = implied_commission_bounds(gross, qty, is_option=is_option)
        if fee < low or fee > high:
            return (f"{where}: {action} Proceeds {M.shown(net, 2):,.2f} does not fit "
                    f"|Quantity| {abs(qty):g} x Price {abs(price):g}"
                    f"{f' x {mult:g}' if is_option else ''} = {M.shown(gross, 2):,.2f} "
                    f"(implied commission {M.shown(fee, 2):,.2f}) — a wrong or shifted "
                    f"column; refusing to book it.")
        return ''

    # Header label -> field. Matching is on lowercased label text with
    # newlines folded, so the bilingual two-line cells ("Currency\nDevise")
    # match. Order matters only for readability.
    _HEADER_LABELS = (
        ('currency', 'currency'),
        ('date', 'date'),
        ('action', 'action code'),
        ('symbol', 'symbol'),
        ('description', 'security description'),
        ('type', 'type code'),
        ('quantity', 'quantity'),
        ('price', 'price'),
        ('proceeds', 'proceeds'),
    )
    _REQUIRED = ('currency', 'date', 'action', 'symbol', 'description',
                 'quantity', 'price', 'proceeds')

    @classmethod
    def label_hits(cls, header: List[str]) -> Dict[str, List[int]]:
        """field -> the header cells whose label matches it (Webull's
        Trading Summary labels, _HEADER_LABELS). Broker detection asks
        the same question (lib/brokerages/detect.py): a header whose
        labels cover every _REQUIRED field is a Webull header."""
        labels = [" ".join(str(c).split()).lower() for c in header]
        out: Dict[str, List[int]] = {}
        for key, needle in cls._HEADER_LABELS:
            # 'date' must not match 'Settlement date'-style labels of
            # other columns; the Trading Summary's date column is
            # labelled exactly "Date".
            hits = [j for j, lab in enumerate(labels)
                    if (lab == needle if key == 'date' else needle in lab)]
            if hits:
                out[key] = hits
        return out

    @classmethod
    def _resolve_columns(cls, header: List[str], path) -> Dict[str, int]:
        cols: Dict[str, int] = {}
        for key, hits in cls.label_hits(header).items():
            needle = dict(cls._HEADER_LABELS)[key]
            if len(hits) > 1:
                # First-match used to win: an inserted 'Gross Proceeds'
                # or 'Price Currency' column silently became the amount
                # or the price (audit R1-98).
                raise BrokerageParseError(
                    f"{path}: ambiguous Webull export layout — "
                    f"{len(hits)} header labels contain {needle!r}: "
                    f"{[header[j] for j in hits]!r}. Refusing to guess "
                    f"which column is the {key}.")
            cols[key] = hits[0]
        missing = [k for k in cls._REQUIRED if k not in cols]
        if missing:
            raise BrokerageParseError(
                f"{path}: unrecognised Webull export layout — could not "
                f"find column(s) {', '.join(missing)} in the header "
                f"{header!r}. Refusing to guess column positions.")
        return cols

    # The broker's exercise/assignment charge on the stock leg
    # (`[accounts.<name>] exercise_fee`, passed by `tjs run` as
    # taxjson-brokerage --exercise-fee): the only evidence in the
    # Trading Summary that separates an exercise/assignment (net = qty x
    # strike +/- the charge) from an ordinary trade at the strike. None
    # (the default): no fee is known, nothing is inferred — every such
    # pair is named as a candidate for the user to check.
    exercise_fee: Optional[float] = None

    def _mark_assignments(self, transactions, expiries, own=None,
                          source='') -> None:
        """A Webull option closed at price 0 is an expiry — UNLESS shares
        of the underlying change hands at the strike within a few days in
        the matching quantity and direction, carrying the account's
        exercise/assignment charge (`exercise_fee`; none configured:
        nothing is inferred, every such pair is named): then it was ASSIGNED (short) or
        EXERCISED (long). Webull's Trading Summary shows both only as a
        $0 option close plus an ordinary stock trade at the strike.
        Booking it as an expiry realizes the premium as its own gain or
        loss instead of folding it into the shares' cost or proceeds
        (ITA s.49(3) for a call, s.49(3.1) for a put; a holder's exercise
        adds the option cost to the shares). Mark both legs ASSIGN — the
        engine's two-row convention.

        The pairing is an inference, so every pair is named on stderr,
        and a trade at the strike carrying an ordinary commission is
        NOT paired (a limit order at a round strike after a worthless
        expiry — audits R1-15/R1-94/R1-175) but named as a candidate.
        Candidates are matched by smallest settle gap across ALL
        options (audit S066-12: file order used to decide). `own` (the
        rows of the file being parsed) limits the messages to pairs
        that touch it; `transactions` may include sibling exports."""
        from datetime import date as _d
        own_ids = ({id(t) for t in own} if own is not None
                   else {id(t) for t in transactions})
        cands = []          # (gap, option index, stock index)
        rejected = []       # (option index, stock index)
        # A $0 close and a stock trade at the strike with the exercise
        # charge whose quantities do not match one-to-one (2 contracts
        # vs two 100-share rows): named, never silently an expiry
        # (audit A2-0617).
        qty_mismatch = []   # (option index, stock index)
        meta = []
        for oi, opt in enumerate(expiries):
            m = re.match(r'^([A-Z.\d]+?)(\d{6})([CP])(\d{8})\.(\w+)$',
                         opt['symbol'])
            if not m:
                meta.append(None)
                continue
            under = opt.get('_under') or f"{m.group(1)}.{m.group(5)}"
            right, strike = m.group(3), int(m.group(4)) / 1000.0
            # The law the message cites follows the project's country
            # (re-audit A2-0723): ITA s.49(3) / s.49(3.1) in Canada,
            # Rev. Rul. 78-182 in the US, none without a country.
            _c = self.law('s.49(3)' if right == 'C' else 's.49(3.1)',
                          'Rev. Rul. 78-182')
            meta.append((strike, f" ({_c})" if _c else ""))
            contracts = abs(float(opt['quantity']))
            # Shares per contract: a ticker.map MULT line, else the
            # size the option's own rows showed (a mini), else 100.
            _size = _deliverable_size(opt, transactions + expiries)
            closed_short = float(opt['quantity']) > 0   # BUY at 0 closes a write
            # Short put / long call -> shares arrive (BUY);
            # short call / long put -> shares leave (SELL).
            want_buy = (right == 'P') == closed_short
            try:
                od = _d.fromisoformat(opt['date'])
            except ValueError:
                continue
            for i, t in enumerate(transactions):
                if t is opt or t['symbol'] != under:
                    continue
                if t.get('broker_account') != opt.get('broker_account'):
                    continue        # another Webull account's export
                q = float(t['quantity'])
                if (q > 0) != want_buy:
                    continue
                if abs(float(t['price']) - strike) > 0.005:
                    continue
                try:
                    gap = (_d.fromisoformat(t['date_settle']) - od).days
                except ValueError:
                    continue
                if not -1 <= gap <= 7:
                    continue
                exercise_fee = (self.exercise_fee is not None and abs(
                    abs(float(t.get('fee') or 0.0))
                    - float(self.exercise_fee)) <= 0.011)
                if abs(abs(q) - contracts * _size) > 1e-6:
                    if exercise_fee:
                        qty_mismatch.append((oi, i))
                    continue
                if not exercise_fee:
                    rejected.append((oi, i))
                    continue
                cands.append((gap, oi, i))
        used_opt, used_stock = set(), set()
        for gap, oi, i in sorted(cands):
            if oi in used_opt or i in used_stock:
                continue
            used_opt.add(oi)
            used_stock.add(i)
            opt, stock = expiries[oi], transactions[i]
            opt['action'] = 'ASSIGN'
            stock['action'] = 'ASSIGN'
            if id(opt) in own_ids or id(stock) in own_ids:
                emit_line(f"note: Webull {source}: inferred an exercise/"
                      f"assignment — {opt['symbol']} closed at $0 on "
                      f"{opt['date']} + {abs(float(stock['quantity'])):g} "
                      f"{stock['symbol']} at the strike {meta[oi][0]:g} "
                      f"settling {stock['date_settle']} (fee "
                      f"{M.shown(float(stock.get('fee') or 0), 2):.2f}); both legs "
                      f"booked ASSIGN (the premium folds into the shares' "
                      f"cost or proceeds{meta[oi][1]}). Check it against "
                      f"the statement.")
            # The shares are acquired/delivered ON the exercise, so the
            # stock leg's trade date is the option leg's date, stamped
            # just after it — both engines then see the option leg
            # stage the premium before the stock leg consumes it.
            stock['date'] = opt['date']
            stock['time'] = '16:00:01'
            # ...and the option leg settles with its stock leg: an
            # exercise or assignment takes its stock leg's date
            # (tax-logic CA-DATE-04 / US-DATE-04; IB's S058-01 twin).
            # On the expiry date alone an unrelated trade settling
            # between the two legs sorted inside the pair (audit
            # A2-1065 / A2-1071).
            opt['date_settle'] = stock['date_settle']
        for oi, i in rejected:
            if oi in used_opt or i in used_stock:
                continue
            opt, stock = expiries[oi], transactions[i]
            if not (id(opt) in own_ids or id(stock) in own_ids):
                continue
            _fee = float(stock.get('fee') or 0)
            why = (f"no exercise/assignment charge is configured for "
                   f"this account ([accounts.<name>] exercise_fee), so"
                   if self.exercise_fee is None else
                   f"an ordinary trade's fee, not the account's "
                   f"{M.shown(float(self.exercise_fee), 2):.2f} exercise/assignment "
                   f"charge (exercise_fee), so")
            emit_line(f"warning: Webull {source}: {opt['symbol']} closed at "
                  f"$0 on {opt['date']} and "
                  f"{abs(float(stock['quantity'])):g} {stock['symbol']} "
                  f"traded at the strike {meta[oi][0]:g} settling "
                  f"{stock['date_settle']} with a "
                  f"{M.shown(_fee, 2):.2f} commission — {why} exercise/assignment "
                  f"was NOT inferred: booked as an expiry plus a "
                  f"separate trade. "
                  f"If the statement shows an exercise/assignment, the "
                  f"premium belongs in the shares' cost or proceeds"
                  f"{meta[oi][1]} — see "
                  f"docs/limits.md 'Webull exercise/assignment inference'.")
        named = set()
        for oi, i in qty_mismatch:
            if oi in used_opt or i in used_stock or oi in named:
                continue
            opt, stock = expiries[oi], transactions[i]
            if not (id(opt) in own_ids or id(stock) in own_ids):
                continue
            named.add(oi)
            emit_line(f"warning: Webull {source}: {opt['symbol']} "
                  f"({abs(float(opt['quantity'])):g} contract(s)) closed at "
                  f"$0 on {opt['date']} and {abs(float(stock['quantity'])):g} "
                  f"{stock['symbol']} traded at the strike {meta[oi][0]:g} "
                  f"settling {stock['date_settle']} with the account's "
                  f"{M.shown(float(self.exercise_fee or 0), 2):.2f} exercise/"
                  f"assignment charge, but the quantities differ "
                  f"(the close or the stock leg is split across rows), so "
                  f"exercise/assignment was NOT inferred: booked as an "
                  f"expiry plus a separate trade. If the statement shows "
                  f"an exercise/assignment, the premium belongs in the "
                  f"shares' cost or proceeds{meta[oi][1]} — book it by hand (see "
                  f"docs/limits.md 'Webull exercise/assignment inference').")

    def _check_zero_closes(self, pool, expiries, source) -> None:
        """A $0 option row (no Price, no Proceeds) is booked only as a
        close: at its expiry, or earlier as the option leg of a paired
        exercise/assignment. A $0 row that OPENS a position (a write or
        a buy with no premium: before the expiry with nothing held, or
        on the side of what is held) is a cut or mangled row and is
        refused; a $0 close before the expiry that found no stock leg is
        named (audit A2-0284). At the expiry a row with nothing held in
        the data closes a position bought before the first export. A $0
        row at the row's own instant (a twin) is no holding: two $0 rows
        of one contract at one instant counted each other as held, so a
        premium-free open passed (TJ-4505); before the expiry, the
        instant's closes on one side together close no more than held."""
        def key(t: Dict[str, Any]) -> tuple[str, str]:
            return (t['date'], t['time'])

        def twin(t: Dict[str, Any], e: Dict[str, Any]) -> bool:
            return (key(t) == key(e) and abs(t.get('price') or 0) < 1e-9
                    and abs(t.get('net_amount') or 0) < 1e-9)
        for e in expiries:
            if e['action'] == 'ASSIGN':
                continue
            mates = [t for t in pool
                     if t is not e and t['symbol'] == e['symbol']
                     and t.get('broker_account') == e.get('broker_account')
                     and key(t) <= key(e)]
            q = float(e['quantity'])
            held = sum(float(t['quantity']) for t in mates if not twin(t, e))
            closing = q + sum(float(t['quantity']) for t in mates
                              if twin(t, e) and (float(t['quantity']) > 0) == (q > 0))
            where = e.get('_where') or source
            exp = parse_option_expiry(e['symbol'])
            at_expiry = bool(exp) and e['date'] >= exp
            # At the expiry, nothing held in the data is a position
            # opened before the first export (missing history, not a
            # cut row); before it, or against a position on the same
            # side, a $0 row cannot be a close.
            if (abs(held) < 1e-9 and not at_expiry) \
                    or (abs(held) > 1e-9 and ((held > 0) == (q > 0)
                                              or abs(q) > abs(held) + 1e-9
                                              or (not at_expiry and abs(closing)
                                                  > abs(held) + 1e-9))):
                raise BrokerageParseError(
                    f"{where}: {'BUY' if q > 0 else 'SELL'} "
                    f"{abs(q):g} {e['symbol']} at $0 (no Price, no "
                    f"Proceeds) opens a position (held before it: "
                    f"{held:g}) — only a close at expiry or an "
                    f"exercise/assignment is booked at $0; a cut or "
                    f"mangled row? Refusing to book a premium-free "
                    f"{'write' if q < 0 else 'buy'}.")
            if exp and not at_expiry:
                emit_line(f"warning: Webull {source}: {e['symbol']} closed at "
                      f"$0 on {e['date']}, before its expiry {exp}, and no "
                      f"stock leg at the strike was found — booked as an "
                      f"expiry (the premium is realized on its own). An "
                      f"early exercise/assignment folds the premium into "
                      f"the shares: check the statement.")

    @staticmethod
    def _warn_ticker_changes(transactions, source, own=None) -> None:
        """Webull identifies a security by its Symbol column only. A
        ticker change with no reorganization row shows up as two
        symbols sharing one Security Description, the new one going
        SHORT — a phantom long plus a short (audit S066-10). The new
        symbol may open with the sale or with a small buy before a sale
        larger than it (audit A2-0290), and the old symbol may sit in an
        earlier yearly export (A2-1067 / A2-1070): `transactions` is
        every export of the folder, and a pair is named only when the
        row that takes the new symbol short is one of `own` (this
        file's rows), so it is named once. Name the pair; a dated .tt
        RENAME line (lib/dated_events) joins them."""
        own_ids = ({id(t) for t in own} if own is not None
                   else {id(t) for t in transactions})
        groups: Dict[tuple, Dict[str, List[Dict[str, Any]]]] = {}
        for t in sorted(transactions, key=lambda t: (t['date'],
                                                     t['time'])):
            desc = (t.get('description') or '').strip().upper()
            if not desc or is_option_symbol(t['symbol']):
                continue
            groups.setdefault((desc, t['currency'],
                               t.get('broker_account') or ''), {}
                              ).setdefault(t['symbol'], []).append(t)
        for (desc, _cur, _acct), syms in groups.items():
            if len(syms) < 2:
                continue
            ordered = list(syms.items())
            for (prev_sym, _rows), (sym, rows) in zip(ordered, ordered[1:]):
                held = 0.0
                for t in rows:
                    held += float(t['quantity'])
                    if held < -1e-9:
                        break
                else:
                    continue
                if id(t) not in own_ids:
                    continue
                if ticker_map_joins(prev_sym, sym):
                    continue    # ticker.map already joins them (A2-1056)
                declared = declared_rename_where(prev_sym, sym)
                if declared:
                    # A .tt RENAME line already books it: a note.
                    emit_line(answered_rename_note(
                        f"Webull {source}", "Webull", prev_sym, sym,
                        declared))
                    continue
                # ATTENTION: on the run console (re-audit A2-0279; the
                # plain warning reached only the .sum).
                emit_line(f"warning: ATTENTION: Webull {source}: {sym} goes "
                      f"short with "
                      f"a SALE on {t['date']} and shares the Security "
                      f"Description {desc!r} with {prev_sym} — likely a "
                      f"ticker change Webull reported without a "
                      f"reorganization row. If so, add the dated change "
                      f"`RENAME {rows[0]['date']} {prev_sym} {sym}` (the "
                      f"first {sym} row here; use the broker's change date "
                      f"if you know it) to a .tt file of this account so "
                      f"both are one position (`tjs renames`).")

    @staticmethod
    def _find_header(lines):
        """Locate the CSV header row in a Webull statement.

        Webull's export shape varies across years and account types:
          1. Single-line header with all three column markers
             (`Currency`, `Date`, `Action Code` on the same line) —
             the modern demo / 2024-25 format.
          2. Two-line header where `Currency` lives on one row and
             `Date`/`Action Code` on the next — some older exports.
          3. Headers that don't carry the literal "Action Code"
             column name at all — last-ditch we scan for the first
             data row containing a BUY/SELL action and return the
             line just before it.

        The parser's downstream row-filter (row[0] must be USD/CAD,
        row[2] must be BUY/SELL) skips any non-data row this
        heuristic accidentally selects, so a loose match is safe.
        A 0-tx parse of a non-empty file is also caught by
        taxjson-brokerage's per-file warning, which is the real
        safety net here.

        (Cycle-4 simplification dropped paths 2 and 3 — the strict
        single-line match returned -1 on Webull export variants that
        had only `Currency` and `Date` on the header line, silently
        producing 0 transactions until the per-file count surfaced
        the gap.)
        """
        # Strict: all three markers on one line (demo / current Webull).
        for i, line in enumerate(lines):
            if "Currency" in line and "Date" in line and "Action Code" in line:
                return i
        # Looser: split header across two physical lines.
        for i, line in enumerate(lines):
            if "Currency" in line and i + 1 < len(lines) and "Date" in lines[i + 1]:
                return i
        # Last-ditch: a data row tells us where the header was.
        for i, line in enumerate(lines):
            if ",BUY," in line or ",SELL," in line:
                return max(0, i - 1)
        return -1
