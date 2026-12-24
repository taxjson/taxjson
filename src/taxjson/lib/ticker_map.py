from taxjson.lib.once import said_set
from taxjson.lib.stage_msg import emit_line
import re
from datetime import datetime

# Delegate the two OCC primitives to the canonical helpers in
# `lib/option_symbols.py`. Previously this module carried its own
# near-duplicate regexes which could drift from the engine's view of "is
# this an option?" — a recipe for subtle classification disagreements
# (e.g. wash-sale vs ticker-map disagreeing on whether `F:CL...` counts).
from taxjson.lib.option_symbols import parse_option_underlying, is_option_symbol
from taxjson.lib.futures_prefixes import (FUTURES_PREFIX_GROUP, FUTURES_PREFIXES,
                                          canonical_futures_symbol)
from taxjson.lib.ca_listing import book_listing

get_underlying = parse_option_underlying
is_option_ticker = is_option_symbol

def is_future_ticker(symbol: str) -> bool:
    """Checks if a symbol is a future (starts with / or \\ or F:)."""
    return symbol.startswith(FUTURES_PREFIXES)

def get_base_ticker_info(symbol: str):
    """
    Extracts the base symbol and extension (currency/exchange) from a string.
    Handles TICKER.EXT or OCC strings.
    """
    parts = symbol.rsplit('.', 1)
    if len(parts) > 1:
        ext = parts[1].upper()
        full_ticker = parts[0]
    else:
        ext = ""
        full_ticker = symbol

    # Handle OCC Options (extract symbol before the date/strike block)
    # e.g., ABC.B271217C00030000 -> ABC.B
    match = re.match(r'^(' + FUTURES_PREFIX_GROUP + r'?[A-Z0-9\.]+?)\d{6}[CP]\d+', full_ticker,
                     re.IGNORECASE)
    if match:
        return match.group(1), ext
    
    return full_ticker, ext

def get_option_type(symbol: str) -> str:
    """Returns 'C' or 'P' from an OCC-style option ticker."""
    match = re.search(r'\d{6}([CP])\d+', symbol, re.IGNORECASE)
    return match.group(1).upper() if match else None

def map_ticker(symbol: str) -> str:
    """A dotted option string in OCC syntax (ABC.17DEC27.12.P ->
    ABC271217P00012000); any other symbol unchanged. (It used to also
    map a US listing to a `.TO` one for a CAD target — never wanted, and
    a silent pooling of a US stock into a nonexistent .TO pool.)"""
    option_pattern = r'^([A-Z0-9]+)\.(\d{1,2}[A-Z]{3}\d{2})\.(\d+(?:\.\d+)?)\.([CP])$'
    match = re.match(option_pattern, symbol, re.IGNORECASE)
    if not match:
        return symbol
    underlying, date_str, strike_str, opt_type = match.groups()
    try:
        # Parse date 19SEP25
        dt = datetime.strptime(date_str.upper(), '%d%b%y')
    except ValueError:
        return symbol
    # Strike: 8 digits (5 integer, 3 decimal), through Decimal —
    # `int(float("4.02") * 1000)` gave 4019 for about half of all
    # sub-$200 cent strikes.
    from decimal import Decimal
    strike_int = int(Decimal(strike_str) * 1000)
    return (f"{underlying.upper()}{dt.strftime('%y%m%d')}{opt_type.upper()}"
            f"{strike_int:08d}")


def class_share_aliases(symbols) -> dict:
    """{option-root listing: class share} for an option root that names
    no share listing among `symbols` but exactly ONE class share of that
    root on the same exchange: RBC books Rogers' Montreal calls under the
    root SAMPLD (SAMPLD271217C00030000.TO) while the shares are SAMPLD.B.TO, and
    the per-underlying reports filed the covered-call gain under a
    phantom SAMPLD.TO ticker (S040-11). Same rule as buy/sell-check
    (S047-01)."""
    import re
    shares = {str(s).strip().upper() for s in symbols
              if s and not is_option_symbol(str(s).strip().upper())}
    by_root: dict = {}
    for s in shares:
        m = re.fullmatch(r"(.+)\.([A-Z]{1,2})\.([A-Z]{1,3})", s)
        if m:
            by_root.setdefault(f"{m.group(1)}.{m.group(3)}", set()).add(s)
    return {r: next(iter(cs)) for r, cs in by_root.items()
            if len(cs) == 1 and r not in shares}


def underlying_of(symbol: str, aliases: dict) -> str:
    """The share listing an option (or a share) groups under: the parsed
    option underlying, mapped through class_share_aliases."""
    sym = str(symbol or "")
    if is_option_symbol(sym):
        und = parse_option_underlying(sym) or sym
        return aliases.get(und.upper(), und)
    return sym


# ---------------------------------------------------------------------------
# ticker.map side rules: the per-symbol lookups that are not renames.
#
# ticker.map is the project's ONE mapping file. Besides the rename rules
# (GLOBAL, TOBASE, JOURNAL, DELETE, DISTINCT, RENAME — parsed by
# lib/map_file.parse_map_file, which hands these lines here),
# it carries four lookup keywords that change no symbol in the books:
#
#   QUOTE       SYMBOL YAHOO_SYMBOL [QTY_RATIO]
#       the Yahoo Finance spelling a price lookup uses for SYMBOL
#       (harvest, the price chain); QTY_RATIO (default 1) converts the
#       position's quantity into the quoted ticker's units (a ticker
#       consumed by a merger, quoted as the acquirer).
#   CRYPTO      SYMBOL YAHOO_ID
#       the Yahoo id of a coin whose ticker collides with another
#       asset (fill-crypto prices `<YAHOO_ID>-USD`; crypto-sends and
#       harvest quote the same id). The only coin ids there are: with no
#       line a coin is `<SYMBOL>-USD`. A trailing `-USD` on YAHOO_ID is
#       dropped (the full pair as Yahoo shows it is accepted).
#   EXTRACT     DESCRIPTION WORDS | CURRENCY | SYMBOL
#       a parser symbol-extraction override: a broker row whose
#       description contains DESCRIPTION WORDS (whole words, any case)
#       and whose currency is CURRENCY ('*' = any) gets SYMBOL — for a
#       security the currency->exchange suffix mislabels (the TSX-only
#       USD unit SAMPLF.U.TO). First matching line wins.
#   T1135       SYMBOL COUNTRY
#       the T1135 domicile of SYMBOL where its listing suffix is wrong
#       (an interlisted company): an ISO 3166 alpha-3 code, or
#       CA/CAN/CANADA/EXCLUDE for "not specified foreign property"
#       (lib/t1135_country). Read by taxjson-t1135 / `tjs t1135`.
#   SIMILAR     A B [C ...]
#       share listings you treat as look-alikes (two index funds on one
#       index, a fund and its Canadian wrapper): two or more, each with
#       its listing suffix, never an option or a future. They stay
#       separate securities (their own ACB pools; nothing is denied),
#       but a loss on one with another bought inside the loss window is
#       a Warning of `tjs run` and a caveat of the planning tools
#       (lib/similar; tax-logic CA-SL-20 / US-WASH-26). Lines sharing a
#       symbol are one group.
#
# and the market-list keywords, each extending or overriding one entry
# of the shipped market data (taxjson/data/markets.toml, lib/markets):
#
#   STABLE      SYMBOL USD|NO     a US-dollar stablecoin (NO: not one)
#   SPLITSHARE  ROOT [YES|NO]     a Canadian split-share corporation
#   INDEXOPT    ROOT [YES|NO]     a US broad-based index option root
#                                 (§1256; US projects)
#   SECFUT      ROOT [YES|NO]     a US security future's root (a single-
#                                 stock or narrow-based index future: not
#                                 a §1256 contract; US projects)
#   EVENING     ROOT [YES|NO]     an option root traded in a Cboe evening
#                                 session (dated the next trading day)
#   MULT        SYMBOL N          an option's contract size (SYMBOL: the
#                                 option, or its root for every series)
#   WITHHOLD    SYMBOL PERCENT [since=YYYY-MM-DD]
#                                 the payer's withholding rate on a
#                                 dividend whose export gives only the
#                                 net (RBC's NON-RES TAX WITHHELD rows):
#                                 its gross is net / (1 - rate), not the
#                                 assumed 15% (TJ-6176); SYMBOL as the
#                                 books spell the payment (`tjs divs`)
#   VENUE       IBCODE SUFFIX|NO  an IB "Listing Exch" code and the listing
#                                 suffix its lines get
#
# These used to be files of their own (yf_ticker.map,
# crypto_ticker.map, ticker_extraction_overrides.txt, t1135.map);
# `tjs migrate` folds an old project's files into ticker.map.
#
# TRADINGVIEW SYMBOL EXCHANGE was a fourth lookup (the exchange prefix of
# the TradingView watchlist export, once tv_exchange.map). The export was
# removed: a TRADINGVIEW line left in a ticker.map is ignored — never a
# problem — and `tjs run` says once that it can be deleted
# (SideRules.retired). `tjs migrate` only renames an old
# tv_exchange.map (RETIRED_MAP_FILES).
# ---------------------------------------------------------------------------

TICKER_MAP_NAME = "ticker.map"
SIDE_KEYWORDS = ("QUOTE", "CRYPTO", "EXTRACT", "T1135", "SIMILAR", "STABLE",
                 "SPLITSHARE", "INDEXOPT", "SECFUT", "EVENING", "MULT",
                 "VENUE", "WITHHOLD")
# The market-list keywords (lib/markets): each extends or overrides one
# entry of taxjson's shipped market data (taxjson/data/markets.toml), or
# gives a fact an export does not (WITHHOLD).
MARKET_KEYWORDS = ("STABLE", "SPLITSHARE", "INDEXOPT", "SECFUT", "EVENING",
                   "MULT", "VENUE", "WITHHOLD")
# A WITHHOLD line's form (parse_side_line; TJ-6176).
WITHHOLD_FORM = "WITHHOLD SYMBOL PERCENT [since=YYYY-MM-DD]"
# Keywords of removed features: lines carrying them are skipped by every
# reader (read_side_rules lists where they are) — {keyword: what went}.
RETIRED_KEYWORDS = {"TRADINGVIEW": "TradingView export removed"}
RENAME_KEYWORDS = ("GLOBAL", "TOBASE", "JOURNAL", "DELETE", "DISTINCT",
                   "RENAME")

# The old per-purpose files ticker.map replaced: {file: keyword}.
LEGACY_MAP_FILES = {
    "yf_ticker.map": "QUOTE",
    "crypto_ticker.map": "CRYPTO",
    "ticker_extraction_overrides.txt": "EXTRACT",
    "t1135.map": "T1135",
}
# Old per-purpose files of REMOVED features: nothing reads them, so no
# command stops for them (no rule could be silently lost); `tjs
# migrate` renames them to <name>.migrated without converting anything.
RETIRED_MAP_FILES = {
    "tv_exchange.map": "TradingView export removed",
}

_CURRENCY_RE = re.compile(r'^(?:[A-Z]{3}|\*)$')


from taxjson.lib.cli_diag import InputContentError as _InputContentError


class LegacyMapFileError(_InputContentError):
    """An old per-purpose map file sits where ticker.map is read: its
    rules would be silently ignored. `tjs migrate` moves them."""


class SideRules:
    """The parsed QUOTE / CRYPTO / EXTRACT / T1135 lines of one
    ticker.map. quote: {SYMBOL: (yahoo, ratio)}; crypto: {SYMBOL: yahoo
    id}; extract: [(description words lower-cased, CURRENCY, SYMBOL)] in
    file order; t1135: {SYMBOL: ISO3 code, or "CA" for not foreign
    property} (lib/t1135_country); t1135_category: {SYMBOL: the form's
    category 1-6} of the T1135 lines that give one; similar: the SIMILAR groups as
    written, [(symbols, where, line)] (similar_groups merges the lines
    that share a symbol); withhold: {SYMBOL: [(since, rate, where, line)]}
    of the WITHHOLD lines, `since` "" from the start, `rate` 0.2 for 20
    (lib/markets `withholding_line`); problems: the lines that cannot be
    read or that contradict an earlier line, as `<file>:<lineno>:
    <message>`; t1135_problems: the ones a T1135 reader must not skip —
    a T1135 line, or a line with no keyword at all (an old t1135.map
    line pasted in); retired: the `<file>:<lineno>` of each skipped line
    of a removed feature (RETIRED_KEYWORDS — a TRADINGVIEW line)."""

    def __init__(self):
        self.quote: dict = {}
        self.crypto: dict = {}
        self.extract: list = []
        self.t1135: dict = {}
        self.t1135_category: dict = {}
        self.similar: list = []
        # market-list lines (lib/markets): {KEY: value}
        self.stable: dict = {}
        self.splitshare: dict = {}
        self.indexopt: dict = {}
        self.secfut: dict = {}
        self.evening: dict = {}
        self.mult: dict = {}
        self.venue: dict = {}
        self.withhold: dict = {}
        self.problems: list = []
        self.t1135_problems: list = []
        self.retired: list = []

    def empty(self) -> bool:
        return not (self.quote or self.crypto or self.extract
                    or self.t1135 or self.similar or self.stable
                    or self.splitshare or self.indexopt or self.secfut
                    or self.evening
                    or self.mult or self.venue or self.withhold)


def _comment_free(raw: str) -> str:
    """A ticker.map line without its `# note` and BOM (the rename
    parser's rule)."""
    return raw.lstrip('﻿').split('#', 1)[0].strip()


def parse_side_line(kw: str, line: str):
    """(kind, key, value) of one comment-free side-rule line whose
    keyword is `kw` (upper case); raises ValueError naming what is
    wrong. kind is the lower-case keyword."""
    body = line.split(None, 1)[1] if len(line.split(None, 1)) > 1 else ""
    if kw == "EXTRACT":
        parts = [p.strip() for p in body.split('|')]
        if len(parts) != 3 or not parts[0] or not parts[2]:
            raise ValueError(
                "EXTRACT needs `EXTRACT description words | CURRENCY | "
                "SYMBOL` (CURRENCY a 3-letter code or '*')")
        desc, cur, sym = parts
        if len(sym.split()) != 1:
            raise ValueError(f"EXTRACT symbol {sym!r} must be one word")
        cur = cur.upper()
        if not _CURRENCY_RE.match(cur):
            raise ValueError(f"EXTRACT currency {parts[1]!r} is not a "
                             f"3-letter code or '*'")
        return "extract", (desc.lower(), cur), extract_symbol(desc, cur,
                                                                sym)
    toks = body.split()
    if kw == "QUOTE":
        if len(toks) not in (2, 3):
            raise ValueError("QUOTE needs `QUOTE SYMBOL YAHOO_SYMBOL "
                             "[QTY_RATIO]`")
        ratio = 1.0
        if len(toks) == 3:
            try:
                ratio = float(toks[2])
            except ValueError:
                ratio = float("nan")
            if not (ratio > 0 and ratio != float("inf")):
                raise ValueError(f"QUOTE ratio {toks[2]!r} must be a "
                                 f"positive number")
        return "quote", book_listing(toks[0]), (toks[1], ratio)
    if kw == "CRYPTO":
        if len(toks) != 2:
            raise ValueError("CRYPTO needs `CRYPTO SYMBOL YAHOO_ID`")
        # Yahoo shows the full pair (`ABC12345-USD`); the id is the part
        # before `-USD`, which the lookups append — copied whole, the
        # pair would have been quoted as `ABC12345-USD-USD`.
        yid = toks[1]
        if yid.upper().endswith("-USD") and len(yid) > 4:
            yid = yid[:-4]
        return "crypto", canonical_futures_symbol(toks[0].upper()), yid
    if kw == "T1135":
        from taxjson.lib.t1135_country import (NOT_FOREIGN,
                                               NOT_FOREIGN_WORDS,
                                               parse_country)
        if len(toks) not in (2, 3):
            raise ValueError(
                f"T1135 needs `T1135 SYMBOL COUNTRY [CATEGORY]` (COUNTRY "
                f"an ISO 3166 alpha-3 code, or "
                f"{'/'.join(NOT_FOREIGN_WORDS)} for not foreign property; "
                f"CATEGORY the form's 1 to 6)")
        code = parse_country(toks[1])
        if len(toks) == 2:
            return "t1135", book_listing(toks[0]), code
        if toks[2] not in ("1", "2", "3", "4", "5", "6"):
            raise ValueError(f"T1135 CATEGORY {toks[2]!r} is not one of "
                             f"the form's categories 1 to 6")
        if code == NOT_FOREIGN:
            raise ValueError(f"a T1135 CATEGORY goes with a foreign "
                             f"country, not {toks[1].upper()}: drop it")
        return "t1135", book_listing(toks[0]), (code, int(toks[2]))
    if kw == "SIMILAR":
        syms = []
        for t in toks:
            if book_listing(t) not in syms:
                syms.append(book_listing(t))
        if len(syms) < 2:
            raise ValueError("SIMILAR needs `SIMILAR A B [C ...]`: two or "
                             "more share listings")
        for s in syms:
            if not _share_listing_spelling(s):
                raise ValueError(
                    f"SIMILAR symbol {s!r} must be a share listing with its "
                    f"suffix (ZZSP.US, ZZVF.TO): never an option, a future "
                    f"or a bare ticker")
        return "similar", tuple(syms), tuple(syms)
    if kw in ("SPLITSHARE", "INDEXOPT", "SECFUT", "EVENING"):
        if len(toks) not in (1, 2) or (
                len(toks) == 2 and toks[1].upper() not in ("YES", "NO")):
            raise ValueError(f"{kw} needs `{kw} ROOT` or `{kw} ROOT NO`")
        root = toks[0].upper()
        if kw == "SECFUT":
            # A futures root may be written with its book prefix
            # (F:ZZQ, /ZZQ).
            root = re.sub('^' + FUTURES_PREFIX_GROUP, '', root)
        root = root.split(".", 1)[0]
        return (kw.lower(), root,
                not (len(toks) == 2 and toks[1].upper() == "NO"))
    if kw == "STABLE":
        if len(toks) != 2 or toks[1].upper() not in ("USD", "NO"):
            raise ValueError("STABLE needs `STABLE SYMBOL USD` (a "
                             "US-dollar stablecoin) or `STABLE SYMBOL NO`")
        return ("stable", canonical_futures_symbol(toks[0].upper()),
                toks[1].upper() == "USD")
    if kw == "MULT":
        if len(toks) != 2:
            raise ValueError("MULT needs `MULT SYMBOL N` (SYMBOL an option "
                             "or its root, N the shares per contract)")
        try:
            n = float(toks[1])
        except ValueError:
            n = float("nan")
        if not (0 < n < float("inf")):
            raise ValueError(f"MULT contract size {toks[1]!r} must be a "
                             f"positive number")
        # The option (or its root) as the books spell it: a future's `/`
        # or `\` prefix is `F:` (backlog TJ-5150).
        return "mult", canonical_futures_symbol(toks[0].upper()), n
    if kw == "WITHHOLD":
        return ("withhold",) + _withhold_line(toks)
    if kw == "VENUE":
        if len(toks) != 2:
            raise ValueError("VENUE needs `VENUE IBCODE SUFFIX` (SUFFIX a "
                             "listing suffix such as TO or L) or `VENUE "
                             "IBCODE NO`")
        suf = toks[1].upper().lstrip(".")
        if suf != "NO":
            from taxjson.lib.markets_data import known_suffixes
            if suf not in known_suffixes():
                raise ValueError(
                    f"VENUE suffix {toks[1]!r} is not a listing suffix "
                    f"taxjson knows ({', '.join(sorted(known_suffixes()))})")
        return "venue", toks[0].upper(), (None if suf == "NO" else suf)
    raise ValueError(f"{kw} is not a ticker.map lookup keyword")


_PERCENT_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")


def _withhold_line(toks: list) -> tuple:
    """(symbol, (since, rate)) of a WITHHOLD line's tokens (WITHHOLD_FORM;
    backlog TJ-6176): SYMBOL a share listing as the books spell it,
    PERCENT a plain decimal from 0 up to (not including) 100, never above
    0 and under 1 (a fraction: 0.2 is 20%; a trailing `%` read too),
    `since=` a date; ValueError naming what is wrong."""
    from taxjson.model import money as M
    if len(toks) not in (2, 3):
        raise ValueError(f"WITHHOLD needs `{WITHHOLD_FORM}` (PERCENT the "
                         f"payer's withholding rate: 20, 12.5)")
    sym = book_listing(toks[0])
    if not _share_listing_spelling(sym):
        raise ValueError(
            f"WITHHOLD symbol {toks[0]!r} must be a share listing with its "
            f"suffix, as `tjs divs` shows the payment (ZZQX.US): never an "
            f"option, a future or a bare ticker")
    text = toks[1][:-1] if toks[1].endswith("%") else toks[1]
    # A plain decimal only: `+20`, `1e1` or `.15` is no percent a slip
    # gives (TJ-6176).
    pct = M.exact_decimal(text) if _PERCENT_RE.match(text) else None
    if pct is None or not 0 <= pct < 100:
        raise ValueError(f"WITHHOLD percent {toks[1]!r} must be a number "
                         f"from 0 up to (not including) 100 (20, 12.5)")
    if 0 < pct < 1:
        # 0.2 is 20% written as a fraction, never a payer's 0.2%.
        raise ValueError(f"WITHHOLD percent {toks[1]!r} is under 1: write "
                         f"the percent (20 for 20%)")
    since = ""
    if len(toks) == 3:
        if not toks[2].startswith("since="):
            raise ValueError(f"WITHHOLD takes `since=YYYY-MM-DD` after the "
                             f"percent, not {toks[2]!r}")
        since = toks[2][len("since="):]
        try:
            ok = datetime.strptime(since, "%Y-%m-%d").strftime("%Y-%m-%d") == since
        except ValueError:
            ok = False
        if not ok:
            raise ValueError(f"WITHHOLD since={since!r} is not a date "
                             f"(YYYY-MM-DD)")
    return sym, (since, M.from_money(pct / 100) + 0.0)


def extract_symbol(desc: str, cur: str, sym: str) -> str:
    """An EXTRACT line's SYMBOL as the books spell it (`cur`: the line's
    CURRENCY, upper case, or '*'); ValueError when the line cannot say.
    Upper case, like every other keyword's: kept as typed, `zyab.TO` was
    an ACB pool of its own beside the broker's ZYAB.TO, and a superficial
    loss across the two was missed (backlog TJ-4600). A Canadian venue's
    listing is ROOT.TO with a dotted preferred series, as every parser
    and .tt row spells it (lib/ca_listing): `ZYAB.V`, `.CN` or
    `.NE` was a pool no broker row joins (backlog TJ-4604). A `.V` is TSX
    Venture only on a CAD line; on a line for another currency, or any,
    it may be a class letter, so it is refused, naming the line to write:
    the Venture listing on the line's own CURRENCY, which selects the
    rows (a CAD on a USD line would match none of them)."""
    from taxjson.lib.ca_listing import (canonical_ca_listing,
                                        is_ca_pref_series)
    from taxjson.lib.option_symbols import is_option_symbol
    s = canonical_futures_symbol(sym.upper())
    if s.startswith(FUTURES_PREFIXES) or is_option_symbol(s):
        return s
    canon = canonical_ca_listing(s, cur if cur == "CAD" else "")
    if canon:
        return canon
    if s.endswith(".V") and len(s) > 2 and not is_ca_pref_series(s):
        root = s[:-2]
        raise ValueError(
            f"EXTRACT symbol {sym!r} on a {cur!r} line: `.V` is "
            f"TSX Venture only in CAD, where the books spell it {root}.TO. "
            f"Write `EXTRACT {desc} | {cur} | {root}.TO` for the Venture "
            f"listing, or `EXTRACT {desc} | {cur} | {s}.US` for a US share "
            f"of class V")
    return s


def _share_listing_spelling(sym: str) -> bool:
    """`sym` is a share listing as the books spell it: ROOT.SFX with a
    suffix taxjson/data/markets.toml knows, not an option contract or a
    future."""
    from taxjson.lib.option_symbols import is_option_symbol
    from taxjson.lib.markets_data import known_suffixes, suffix_of
    s = str(sym or "").strip().upper()
    return (suffix_of(s) in known_suffixes()
            and not s.startswith(FUTURES_PREFIXES)
            and not is_option_symbol(s))


def similar_groups(rules: "SideRules") -> list:
    """The SIMILAR groups of a map, lines sharing a symbol merged (a
    symbol is in one group): [[symbols, sorted]], sorted."""
    parent: dict = {}

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x
    for syms, _where, _line in rules.similar:
        first = find(syms[0])
        for s in syms[1:]:
            r = find(s)
            if r != first:
                parent[r] = first
    groups: dict = {}
    for syms, _where, _line in rules.similar:
        for s in syms:
            groups.setdefault(find(s), set()).add(s)
    return sorted(sorted(g) for g in groups.values())


def similar_index(groups) -> dict:
    """{symbol: the other symbols of its group (sorted)}."""
    out: dict = {}
    for g in groups:
        for s in g:
            out[s] = [x for x in g if x != s]
    return out


def similar_where(rules: "SideRules", a: str, b: str) -> tuple:
    """(where, line) of the first SIMILAR line naming both `a` and `b`,
    else of the first line naming either (two lines joined through a
    third symbol), else ("", "")."""
    a, b = str(a).upper(), str(b).upper()
    either = None
    for syms, where, line in rules.similar:
        if a in syms and b in syms:
            return where, line
        if either is None and (a in syms or b in syms):
            either = (where, line)
    return either or ("", "")


def add_side_rule(rules: "SideRules", kind: str, key, value,
                  where: str, line: str) -> None:
    """Record one parsed side rule; a second line giving the same key
    another value is a problem (one symbol, one answer). A SIMILAR line
    is a group: lines sharing a symbol merge (similar_groups), so no
    second line contradicts a first; a line repeating one exactly is
    recorded once."""
    if kind == "similar":
        if any(set(s) == set(key) for s, _w, _l in rules.similar):
            return
        rules.similar.append((tuple(key), where, line))
        return
    if kind == "extract":
        for (d, c, s) in rules.extract:
            if (d, c) == key and s != value:
                rules.problems.append(
                    f"{where}: EXTRACT {key[0]!r} | {key[1]} is already "
                    f"mapped to {s} by an earlier line (the first "
                    f"match wins, so this line would never apply): "
                    f"{line!r}")
                return
            if (d, c) == key:
                return
        rules.extract.append((key[0], key[1], value))
        return
    if kind == "withhold":
        # Lines of one symbol in force from one date (two without since=,
        # or two with the same): one rate a day, both lines named, even
        # when they agree (TJ-6176).
        since, rate = value
        lines = rules.withhold.setdefault(key, [])
        for s0, _r0, w0, l0 in lines:
            if s0 == since:
                rules.problems.append(
                    f"{where}: WITHHOLD {key} is in force from "
                    f"{('since=' + since) if since else 'the start (no since=)'} "
                    f"on two lines, {w0} ({l0!r}) and this one — keep "
                    f"one: {line!r}")
                return
        lines.append((since, rate, where, line))
        lines.sort(key=lambda x: x[0])
        return
    if kind == "t1135" and isinstance(value, tuple):
        # `T1135 SYMBOL COUNTRY CATEGORY`: the country as any T1135
        # line's, the category beside it.
        n = len(rules.problems)
        add_side_rule(rules, kind, key, value[0], where, line)
        if len(rules.problems) == n:
            add_side_rule(rules, "t1135_category", key, value[1], where,
                          line)
        return
    table = getattr(rules, kind)
    if key in table and table[key] != value:
        what = "T1135" if kind == "t1135_category" else kind.upper()
        rules.problems.append(
            f"{where}: {what} {key} is given twice with different "
            f"values ({table[key]!r} and {value!r}) — keep one: {line!r}")
        return
    table[key] = value


def read_side_rules(path) -> "SideRules":
    """The side rules of the ticker.map at `path`. A line whose first
    word is no ticker.map keyword at all is a problem too (an old
    yf_ticker.map / ticker_extraction_overrides.txt line pasted in
    without its keyword). Raises OSError/InputReadError when the file
    cannot be read."""
    from pathlib import Path
    from taxjson.lib.cli_diag import read_text_utf8
    p = Path(path)
    return side_rules_from_text(read_text_utf8(p), p.name)


def side_rules_from_text(text: str, name: str = TICKER_MAP_NAME
                         ) -> "SideRules":
    """read_side_rules of a map's text, `name` its file name in the
    messages."""
    rules = SideRules()
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _comment_free(raw)
        if not line:
            continue
        kw = line.split()[0].upper()
        where = f"{name}:{lineno}"
        if kw in RENAME_KEYWORDS:
            continue
        if kw in RETIRED_KEYWORDS:
            rules.retired.append(where)
            continue
        if kw not in SIDE_KEYWORDS:
            msg = (f"{where}: line has no ticker.map keyword "
                   f"({'/'.join(RENAME_KEYWORDS + SIDE_KEYWORDS)}): "
                   f"{line!r}")
            rules.problems.append(msg)
            rules.t1135_problems.append(msg)
            continue
        try:
            kind, key, value = parse_side_line(kw, line)
        except ValueError as e:
            rules.problems.append(f"{where}: {e}: {line!r}")
            if kw == "T1135":
                rules.t1135_problems.append(rules.problems[-1])
            continue
        n = len(rules.problems)
        add_side_rule(rules, kind, key, value, where, line)
        if kind == "t1135" and len(rules.problems) > n:
            rules.t1135_problems.append(rules.problems[-1])
    return rules


def legacy_map_files(directory) -> list:
    """The old per-purpose map files present in `directory` (names)."""
    import os
    from pathlib import Path
    d = Path(directory)
    return [n for n in LEGACY_MAP_FILES if os.path.lexists(d / n)]


def refuse_legacy_map_file(directory, name: str) -> None:
    """Raise LegacyMapFileError when the old file `name` is in
    `directory`: its rules now live in ticker.map, and reading neither
    would silently drop them."""
    import os
    from pathlib import Path
    if os.path.lexists(Path(directory) / name):
        raise LegacyMapFileError(
            f"{Path(directory) / name}: {name} is no longer read — its "
            f"lines are now `{LEGACY_MAP_FILES[name]}` lines in "
            f"ticker.map. Run `tjs migrate` in the project (preview "
            f"with --dry-run).")


def find_ticker_map(dirs):
    """The first ticker.map in `dirs` (paths), or None. Each searched
    folder holding an old per-purpose map file is refused
    (LegacyMapFileError) — never silently skipped."""
    from pathlib import Path
    for d in dirs:
        for name in LEGACY_MAP_FILES:
            refuse_legacy_map_file(d, name)
        p = Path(d) / TICKER_MAP_NAME
        if p.is_file():
            return p
    return None


# The map messages (a problem line, a no-op line) said (lib/once):
# `tjs run` reads the map in many in-process passes and the
# checklist in many checks, and each said every line again (one map
# line warned 22 times, folded to 2 + a count: backlog TJ-0112,
# TJ-0126). A captured stage is a process of its own, so its .diag
# keeps its line; `tjs run` starts each run afresh.
MAP_MESSAGES_SAID = said_set()


def map_problem_line(msg: str) -> str:
    """The loader's line for a map line `tjs run` refuses (`msg`:
    `<file>:<n>: <message>`)."""
    return (f"warning: ticker.map problem: {msg} (`tjs run` refuses "
            f"this map)")


def mark_map_problems_said(problems) -> None:
    """Count the loader's lines for `problems` as said:
    a command whose own output names them (the checklist's format step)
    is not followed by the same lines from each check that reads the
    map (backlog TJ-0112). A captured stream still gets every line."""
    MAP_MESSAGES_SAID.update(map_problem_line(m) for m in problems)


def say_map_message(text: str) -> None:
    """emit_line(`text`) on stderr: every time while it is captured (a
    stage's .diag keeps every pass's line), once (lib/once) while it
    is shown to a person."""
    import sys
    from taxjson.lib.stage_msg import _captured
    if not _captured(sys.stderr):
        if text in MAP_MESSAGES_SAID:
            return
        MAP_MESSAGES_SAID.add(text)
    emit_line(text, file=sys.stderr)


def side_rules_in(dirs) -> "SideRules":
    """The side rules of the first ticker.map in `dirs` (an empty set
    when none). A line that cannot be read is skipped with a warning
    naming it, once (`tjs run` refuses such a map up front)."""
    p = find_ticker_map(dirs)
    if p is None:
        return SideRules()
    rules = read_side_rules(p)
    for msg in rules.problems:
        say_map_message(map_problem_line(msg))
    return rules
