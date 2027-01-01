"""Shared report-layer primitives: the books' report files and the
report views' tables.

Every report tool used to carry its own copy of a comment-tolerant JSON
loader (gains/base JSON files may contain '#'-prefixed comment lines,
e.g. from --full-traces) — ~10 copies — and of a fixed-width table
renderer — 7 independent implementations. Each copy was a drift point:
a fix landing in one tool and not the others is exactly the bug class
the 2026-07 audits kept finding. This module is the single home of the
loader, of which gains file a view reads (`resolve_gains_files`, the
wash inputs) and of `format_report_table`, the report views' table over
whitespace-tokenized row strings.

The numbers and the structured-cell table (`fmt_money`, `fmt_qty`,
`render_table`, `align_columns`) are lib/report_fmt's, below lib/out;
the grant-timing writes' closes lib/grant_writes'; the account report's
JSON lib/account_report's (step 8 of the architecture plan: lib's import
cycle).
"""

import json
from pathlib import Path
from typing import (Any, Callable, Collection, Dict, FrozenSet, Iterable, Iterator, Mapping,
                    Optional)

from taxjson.lib.once import said_set
from taxjson.lib.out import fit_table
from taxjson.lib.report_fmt import _tokenize, align_columns


def format_report_table(rows: "list[str]", padding: str = "   ",
                        rule_before_last: bool = False, *,
                        fit: bool = False, drop=(), key=0,
                        width_: "Optional[int]" = None,
                        left_out: "Optional[list[str]]" = None) -> "list[str]":
    """Aligned table lines (first row is the header) with a wider column
    gap and a `---` underline beneath the header — for the readable report
    views, as opposed to the compact taxtext logs. `rule_before_last` also
    rules off the final row (e.g. a TOTAL). Returns the list of lines.

    `fit=True`: the house table (docs/output-style.md) — lib/out.fit_table
    over the same cells: two-space gaps, numeric columns right-aligned,
    and when wider than the width the `drop` columns go first (indexes,
    least important first), then one record per row headed by the `key`
    column(s). Opt in per table, after checking no program reads its rows
    (the doc lists the ones that are read). `left_out`: fit_table's, the
    headings of the columns dropped."""
    if fit:
        cells = _tokenize(rows)
        if not cells:
            return []
        body = cells[1:]
        foot = []
        if rule_before_last and len(body) > 1:
            body, foot = body[:-1], body[-1:]
        return fit_table(cells[0], body, foot=foot, drop=drop, key=key,
                         width_=width_, left_out=left_out)
    aligned = align_columns(rows, padding=padding, numeric_right=True)
    if not aligned:
        return []
    width = max(len(ln) for ln in aligned)
    out = [aligned[0], "-" * width]
    body = aligned[1:]
    for i, line in enumerate(body):
        if rule_before_last and i == len(body) - 1:
            out.append("-" * width)
        out.append(line)
    return out


def strip_report_comments(lines: Iterable[str]) -> str:
    """Drop '#'-prefixed lines (leading whitespace tolerated) and rejoin.
    `lines` is any iterable of newline-terminated strings (an open file,
    sys.stdin, text.splitlines(keepends=True))."""
    return "".join(line for line in lines
                   if not line.lstrip().startswith('#'))


def _refuse_non_finite(token: str):
    # json.loads reads the non-standard NaN / Infinity tokens as floats;
    # a report built on one printed NaN figures at exit 0 (issue #8).
    raise ValueError(f"holds a non-finite number ({token})")


def parse_report_json(text: str) -> Any:
    """json.loads over comment-stripped text (NaN / Infinity refused)."""
    return json.loads(strip_report_comments(text.splitlines(keepends=True)),
                      parse_constant=_refuse_non_finite)


def load_report_json(path: Optional[Path] = None) -> Any:
    """THE report-layer JSON loader: read `path` (or sys.stdin when None),
    strip '#' comment lines, parse. Raises OSError / json.JSONDecodeError
    exactly like the inline copies it replaces — callers keep their own
    error policy — and a ValueError for a NaN / Infinity token."""
    if path is not None:
        # utf-8-sig: a BOM is dropped (re-audit A2-1412).
        with open(path, 'r', encoding='utf-8-sig') as f:
            return json.loads(strip_report_comments(f),
                              parse_constant=_refuse_non_finite)
    # UTF-8 whatever the locale, as files are read (A2-1219).
    import io
    from taxjson.lib.cli_diag import read_stdin_utf8
    return json.loads(strip_report_comments(io.StringIO(read_stdin_utf8())),
                      parse_constant=_refuse_non_finite)


def resolve_gains_files(cache, account: Optional[str] = None, *,
                        prefer_wash: bool = True,
                        warn_stale: bool = True,
                        accounts: Optional[Iterable[str]] = None) -> "dict[str, Path]":
    """THE canonical discovery of per-account gains files under work/.

    The 2026-07b audit found six hand-copied variants of this walk in
    the commands running TWO different policies (`tjs sum`/`list`
    read pre-wash files while carryover/t1135/wash-sales preferred the
    wash-adjusted ones), so totals disagreed across commands whenever a
    cross-account wash disallowance fired. Every consumer goes through
    here now.

    Returns {account: path}, sorted by account. With prefer_wash (the
    default — the wash-adjusted numbers are what a return reports), an
    account's cross-account `<acct>_gains_wash.json` wins over its
    `<acct>_gains.json` when both exist. With prefer_wash=False the
    plain file is required — pre-wash means pre-wash, no fallback.
    Raw/native derivatives (_raw_gains, _raw_base_gains) are never
    returned. Accounts with no qualifying file are omitted; the caller
    owns the empty-result policy. `warn_stale=False`: no word about a
    stale wash file (a full run snapshotting the books it is about to
    rebuild, backlog TJ-0154); none either where the command's books' state
    check judged these books (`books_judged`: that check says it, in its
    warning and the command's document, TJ-6003). Of a wash file no stage
    of the project writes (`no_stage_writes`), which no run cures, the
    move instruction instead (TJ-6185). A wash file no stage of the project
    writes (`no_stage_writes`) is never served: the account's plain gains
    are, with the timeline beside them, as the run's readers read them
    (`vouched_gains`): every view reads the run's books, and the filing
    commands refuse the file, naming it with its cure (TJ-6219).
    `accounts`: these accounts' only (the
    configured ones: work/ may still hold the books of an account
    taxjson.toml no longer names, which a full run sweeps after its
    checks across accounts, backlog TJ-4301).
    """
    cache = Path(cache)
    if account is not None:
        names = [account]
    elif accounts is not None:
        names = sorted(set(accounts))
    else:
        # (`book_account`: never a raw derivative, a pass's dot-file, an
        # empty name or a .tt file's conversion: TJ-6185)
        names = account_names(cache, (_PLAIN, _WASHED))
    out: "dict[str, Path]" = {}
    import sys as _sys
    judged = str(cache.resolve()) in _STATE_JUDGED
    for name in names:
        wash = cache / f"{name}_gains_wash.json"
        main = cache / f"{name}_gains.json"
        if prefer_wash and wash.exists() and no_stage_writes(cache, name, wash.name):
            # No run's file: the plain gains, or none (TJ-6219).
            if main.exists():
                out[name] = main
            continue
        if prefer_wash and wash.exists():
            # `run --account X` rebuilds X's books but skips the
            # cross-account wash pass — the preferred wash file is then
            # STALE, and sum/form-export/t1135/reconcile-slips served it
            # silently (2026-09 audit). Loud, not fatal: partial runs
            # are a legitimate iteration loop. Said by the run-state
            # check where it judged these books (`books_judged`, TJ-6003).
            newer = stale_wash_inputs(wash) if warn_stale and not judged else []
            # Said once in a chain (harvest and checklist read the books
            # twice), for each project's file (`tjs -C a sum -- -C b sum`).
            said = (str(wash.resolve()), tuple(newer))
            if newer and said in _STALE_SAID:
                newer = []
            if newer:
                _STALE_SAID.add(said)
                from taxjson.lib.stage_msg import emit_line
                why = (WASH_REPLACED if wash_replaced(wash) else
                       f"was built before {', '.join(newer)} changed")
                emit_line(f"warning: {wash.name} {why} — wash-adjusted "
                          f"numbers are "
                          f"stale (run a full `tjs run` before "
                          f"filing from this output).",
                          file=_sys.stderr)
            out[name] = wash
        elif main.exists():
            out[name] = main
    return out


def stray_wash(p: Path) -> bool:
    """Whether `p` is a wash file (`<account>_gains_wash.json`) no record
    shows taxjson wrote as it is now (lib/records `vouched`: put there by
    hand, edited or restored since, a link): the run's readers never read
    it (`vouched_gains`, TJ-6185)."""
    from taxjson.lib.records import OK, vouched
    return Path(p).name.endswith(_WASHED) and vouched(Path(p)) != OK


def vouched_gains(cache: Path, name: str, served: Optional[Path]) -> Optional[Path]:
    """Account `name`'s gains as the run reads them: `served` (the file
    `resolve_gains_files` gives), but for a wash file no record vouches
    for (`stray_wash`) the plain gains in `cache` (work/), None without
    one: the one rule of every reader of the books a run makes (the wash
    radar, the options reports, the closing summary, the solver's check,
    the in-kind check, the comparison's copy), so none reads a wash file
    no stage of the run wrote (TJ-6185). The filing commands refuse it,
    naming it."""
    if served is not None and stray_wash(served):
        plain = Path(cache) / f"{name}{_PLAIN}"
        return plain if plain.is_file() else None
    return served


# The rows of the run's table (pipeline/stage_table ROWS; held to it by
# tests/test_stage_table.py) that write the other work/ files a filing
# command or a view reads: the base books, a crypto account's too, the native
# books, the parses, the registered accounts' merged book and the passes'
# merged books.
READ_ROWS = ("base", "crypto_base", "gains", "split", "wash", "raw", "raw_gains",
             "crypto_filled", "sheltered", "blend_base", "tt", "parse")
# What a run writes there beside its table's rows and they read too: the
# captured warnings (what `tjs form-export` says the books miss is read from
# them), in-kind moves, loss overrides, split findings, skipped accounts and
# the cross-listings found.
READ_NOTES = ("*.diag", "in_kind.json", "loss_overrides.json", "*_split_findings.state",
              "skipped_accounts.json", "cross_listings.state")


def replaced_files(cache: Path, said: Collection[str] = ()) -> "list[str]":
    """The files in `cache` (work/) that the last run left and that are not
    there as it left them, by its own records (lib/records `vouched`): other
    bytes, or none. Those the readers read (READ_ROWS in the run's list, and
    READ_NOTES, each with a record while it stands). A crypto account's base book put back from an older run
    was read by `tjs t1135` and `tjs carryover` as this run's, its gains file
    alone checked (TJ-6075). Left out: `said`, the names another problem
    already gives, a file with no record of a run's (nothing to compare:
    `written_replaced`), and a damaged book (its readers' errors say it,
    TJ-0641)."""
    from taxjson.lib.records import ABSENT, CHANGED, DEPS_DIR, vouched
    cache = Path(cache)
    names = {k[len("work/"):] for k, v in (last_listing(cache) or {}).items()
             if k.startswith("work/") and v is not None and v["row"] in READ_ROWS}
    names |= {p.name[:-len(".json")] for n in READ_NOTES
              for p in (cache / DEPS_DIR).glob(f"{n}.json")}

    def moved(name: str) -> bool:
        p, got = cache / name, vouched(cache / name)
        if got == ABSENT:
            return (cache / DEPS_DIR / f"{name}.json").is_file()
        try:
            return got == CHANGED and (not name.endswith(".json")
                                       or isinstance(json.loads(p.read_bytes()), dict))
        except (OSError, ValueError):
            return False
    return sorted(n for n in names - set(said) if moved(n))


def vouched_gains_files(cache: Path, account: Optional[str] = None,
                    **kw: Any) -> "dict[str, Path]":
    """`resolve_gains_files(cache, account, **kw)`, each account's file as
    the run reads it (`vouched_gains`); the resolver's word on a stale wash
    file said only of one it reads: of a wash file it does not, a run's
    reader said "run a full `tjs run`" before the run had decided what it
    writes, where the run's own word is to move it out (TJ-6220)."""
    out: "dict[str, Path]" = {}
    for name, p in resolve_gains_files(cache, account, **{**kw, "warn_stale": False}).items():
        got = vouched_gains(Path(cache), name, p)
        if got is not None:
            out[name] = got
    if kw.get("warn_stale", True):
        for name in [n for n, p in out.items() if p.name.endswith(_WASHED)]:
            resolve_gains_files(cache, name, **kw)
    return out


# The blended (cross-account) passes' record of what each wash file was
# built from: {"wash": {<acct>_gains_wash.json: {"blend", "wash": fp,
# "inputs": {name: fp | None}}}} with fp = {size, mtime_ns, sha256}.
# Dot-prefixed: no account discovery glob may see it.
# A wash pass's own record (what it read) is the `wash` field of its wash
# file's record (lib/records; work/.wash_inputs.json until TJ-1804).
WASH_FIELD = "wash"


def _sha256(p: Path) -> str:
    from taxjson.lib.records import sha256_file
    digest = sha256_file(p)
    if digest is None:
        raise OSError(f"{p}: cannot be read")
    return digest


# The stale-wash warnings already given (lib/once).
_STALE_SAID = said_set()
# The work/ folders whose books a command's run-state check judged (cli/
# books_checks `_run_state_problems`): a stale wash file there is that
# check's problem, said in its warning and the command's document alike
# (`books_state`), never in a line of the resolver's beside a document that
# reads clean (backlog TJ-6003).
_STATE_JUDGED = said_set()


def books_judged(cache: Path) -> None:
    """The run-state check judged the books in `cache` (`_STATE_JUDGED`):
    `resolve_gains_files` says nothing of their wash files."""
    _STATE_JUDGED.add(str(Path(cache).resolve()))


def _fingerprint(p: Path) -> "Optional[dict]":
    """size + mtime_ns + sha256 of a file; None when it does not exist."""
    try:
        st = p.stat()
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                "sha256": _sha256(p)}
    except OSError:
        return None


def _matches(fp: Any, p: Path) -> bool:
    """Is `p` still the file `fp` fingerprinted (None: still absent)?
    Size and mtime equal is a match; a file rewritten with the same
    bytes (a run that changed nothing) matches by its hash."""
    try:
        st = p.stat()
    except OSError:
        return fp is None
    if not isinstance(fp, dict):
        return False
    if st.st_size != fp.get("size"):
        return False
    if st.st_mtime_ns == fp.get("mtime_ns"):
        return True
    try:
        return _sha256(p) == fp.get("sha256")
    except OSError:
        return False


def _wash_record(wash: Path) -> "Optional[dict]":
    """What the pass that wrote `wash` read (record_wash_inputs), from the
    wash file's record; None when there is none (an older taxjson's)."""
    from taxjson.lib.records import read_record
    w = (read_record(Path(wash)) or {}).get(WASH_FIELD)
    return w if isinstance(w, dict) else None


def wash_replaced(wash: Path) -> bool:
    """Whether the wash file `wash` is not the one the pass that wrote it
    recorded (record_wash_inputs): its record names that pass's inputs
    and the file the pass left (size, time, sha256), and `wash` is another
    (copied over it, restored from a backup or another project's work/).
    False with no record (an older taxjson's: stale_wash_inputs judges it
    by file times) and for a file no longer there (backlog TJ-6000). By
    the hash alone: a copy of the same size given the recorded time is
    another file too. False for a damaged file (unreadable, not JSON, not a
    JSON object): the readers' own errors say what it is (TJ-0641)."""
    rec = _wash_record(wash)
    if not (isinstance(rec, dict) and isinstance(rec.get("inputs"), dict)):
        return False
    wash = Path(wash)
    fp = rec.get("wash")
    try:
        if isinstance(fp, dict) and _sha256(wash) == fp.get("sha256"):
            return False
        return isinstance(json.loads(wash.read_bytes()), dict)
    except (OSError, ValueError):
        return False


# What a refusal or warning says of a wash file `wash_replaced` finds.
WASH_REPLACED = "is not the file the last wash pass wrote (replaced or restored since)"


def stale_wash_text(wash: Path) -> str:
    """Why the wash file `wash` is stale, for a message: "older than X, Y"
    (stale_wash_inputs), or that it is not the file its pass wrote
    (`wash_replaced`: WASH_REPLACED); "" when it is current."""
    stale = stale_wash_inputs(wash)
    if not stale:
        return ""
    if wash_replaced(wash):
        return f"{Path(wash).name} {WASH_REPLACED}"
    return f"older than {', '.join(stale)}"


def written_replaced(out: Path) -> bool:
    """Whether the work/ file `out` is not the one the last run wrote: its
    record (lib/records, pipeline/freshness) holds the sha256 of the bytes
    that run left (`out`), and `out` is other bytes (copied over it,
    restored from a backup or another project's work/). False with no record
    or none of those bytes (an older taxjson's: nothing to compare), for a
    file no longer there, and for a damaged one (unreadable, not JSON, not a
    JSON object: its readers' own errors say what it is, TJ-0641). A plain
    gains file an account with no wash pass files from (backlog TJ-6038), the
    report beside it that `tjs sum` reads (cli/estimate `_account_aggregate`,
    TJ-6051)."""
    from taxjson.lib.records import read_record
    rec = read_record(Path(out)) or {}
    if not isinstance(rec.get("out"), str):
        return False
    try:
        if _sha256(Path(out)) == rec["out"]:
            return False
        return isinstance(json.loads(Path(out).read_bytes()), dict)
    except (OSError, ValueError):
        return False


# What a refusal or warning says of a gains file `written_replaced` finds.
GAINS_REPLACED = "is not the file the last run wrote (replaced or restored since)"

# The rates file the books were converted at (pipeline/stages `_rates_build`).
RATES_FILE = "to_base.csv"
RATES_REPLACED = ("is not the file the last `tjs run` wrote (edited, replaced or removed "
                  "since, or its record gone): the books were converted at the rates it "
                  "held, and the views read it again")


# A field of the last run's list (work/.deps/run.json, lib/records
# RUN_FIELDS): why the run that wrote it kept an earlier run's rates after
# its refresh failed (pipeline/stages `_rates_build`, run_state
# `rates_kept`); every run writes its list whole (pipeline/stage_table
# `commit_run`), so a run that refreshes the rates, or finds them current,
# leaves none. The rates' own record stays as the run that wrote them left
# it (TJ-6184).
RATES_KEPT_FIELD = "rates_kept"
RATES_KEPT = ("holds an earlier run's rates: the last `tjs run` could not refresh them "
              "(its refresh failed), so they may end before the dates the books need")


def rates_not_refreshed(cache: Path) -> bool:
    """Whether the last run kept an earlier run's rates file after its
    refresh failed (RATES_KEPT_FIELD in its list, read as every reader reads
    it: lib/records `run_doc`; a list with none, an older run's too, is a
    run's that refreshed them): the rates may end before a date the books
    needed, where the converter takes a rate up to five days before it. A
    list rejected or gone lists no books: they are refused as unlisted
    (`unlisted_books`, TJ-6184)."""
    return isinstance(_run_doc(Path(cache)).get(RATES_KEPT_FIELD), str)


def rates_replaced(cache: Path) -> bool:
    """Whether work/to_base.csv is not the file the last run that completed
    wrote and converted the books at: its bytes are not its record's `out`
    (lib/records: edited, replaced or removed since; one with no record, or
    a record a run that stopped left, `pending` alone, vouches for nothing),
    nor the digest the books' own records hold for it (their inputs
    `work/to_base.csv`: the base books, and the merge a base book's record
    names as its input, a file restored with its own record; an obsolete
    merge no base book read is not asked), or it is absent where the last
    run's list names it, so the views that read the rates again (the FX cash
    ledger, gains-cra's rates) would not read the ones the books were
    converted at (TJ-6184). The file is read as `tjs run` and `tjs clean`
    read it (lib/records `vouched`, completed: a link or a record that is
    no record taxjson writes vouches for nothing, TJ-6212). False with
    neither the file, nor such a record or list entry: no run wrote one."""
    from taxjson.lib.records import ABSENT, OK, read_record, sha256_file, vouched
    cache = Path(cache)
    rates = cache / RATES_FILE
    there = rates.exists() or rates.is_symlink()
    out = (read_record(rates) or {}).get("out")
    if vouched(rates, completed=True) not in (OK, ABSENT) or (
            not there and isinstance(out, str)):
        return True
    if not there and f"work/{RATES_FILE}" in (last_listing(cache) or {}):
        return True
    now = sha256_file(rates) if there else None
    key = f"work/{RATES_FILE}"

    def inputs_of(book: Path) -> Dict[str, Any]:
        got = (read_record(book) or {}).get("inputs") if book.is_file() else None
        return got if isinstance(got, dict) else {}
    for a in account_names(cache, ("_base.json",)):
        base, merged = inputs_of(cache / f"{a}_base.json"), f".{a}_merged.json"
        read = [base] + ([inputs_of(cache / merged)] if f"work/{merged}" in base else [])
        if any(key in i and i[key] != now for i in read):
            return True
    return False


# A field of the last run's list (work/.deps/run.json, lib/records
# RUN_FIELDS): the rows of the books it built dated after the last rate their
# source has published (`rates_late`), each with the tax year its figure lands
# in, so `tjs sum`, the views and the filing commands read the run's verdict,
# never every book again (TJ-6213). Every run writes its list whole
# (pipeline/stage_table `commit_run`): a run with no such row leaves none.
RATES_LATE_FIELD = "rates_late"


# A field of the last run's list beside it: the rows of the books that run
# built converted at a rate that stands in for the Bank of Canada's noon rate
# (`rates_without_noon`), in the shape and for the readers RATES_LATE_FIELD
# has (TJ-6525).
RATES_NOT_NOON_FIELD = "rates_not_noon"


def _rates_text(cache: Path) -> str:
    """work/to_base.csv's text, read as a regular file ("" when it is none)."""
    from taxjson.lib.records import OK, read_regular
    got = read_regular(cache / RATES_FILE, keep=True)
    try:
        return got.data.decode("utf-8") if got.status == OK and got.data else ""
    except ValueError:
        return ""


def _converted_rows(cache: Path, settings: Any
                    ) -> "Iterator[tuple[str, str, list[Any]]]":
    """(currency, day, [row, account, year]) of each row of a base book in
    `cache` (work/, `account_names`) converted from another currency (its
    `trade_currency`, a calendar key's too: 'CAD+USD'): the day whose rate
    converts it (lib/exchange_rates `rate_date`, the converter's), the row as
    "<day> <action> <symbol>", its book's account and the tax year its figure
    lands in, read as the year filter of the gains reads every row (lib/
    pipeline `in_year`): income by its income date (lib/income_dating
    `IncomeRules.income_date`: a Canadian trust's distribution by its record
    date, a US January RIC dividend on Dec 31), any other row by the date of
    the project's basis (lib/country `settings_tax_date`: Canada's
    settlement, the US's trade date); None when no year reads. Each book read
    as a regular file; one that does not read gives no row (other checks say
    it)."""
    from taxjson.lib.country import settings_tax_date
    from taxjson.lib.exchange_rates import PAID_DATE_ACTIONS, rate_date
    from taxjson.lib.income_dating import IncomeRules
    from taxjson.lib.records import OK, read_regular
    key = "date_settle" if settings_tax_date(settings) == "settle" else "date"
    try:
        income_date: Any = IncomeRules.from_settings(settings).income_date
    except ValueError:
        income_date = None          # (no year reads: in every year's scope)

    def year(tx: Dict[str, Any]) -> Optional[int]:
        d = str((income_date(tx) if income_date else "") if tx.get("action") in PAID_DATE_ACTIONS
                else tx.get(key) or tx.get("date") or "")
        return int(d[:4]) if d[:4].isdigit() else None
    for a in account_names(cache, ("_base.json",)):
        got = read_regular(cache / f"{a}_base.json", keep=True)
        try:
            doc = json.loads(got.data.decode("utf-8") if got.status == OK and got.data else "{}")
        except (ValueError, RecursionError):
            doc = {}
        txs = doc.get("transactions") if isinstance(doc, dict) else None
        for tx in txs if isinstance(txs, list) else []:
            if not isinstance(tx, dict):
                continue
            day, own = rate_date(tx)[:10], str(tx.get("currency") or "").upper()
            for cur in {k.strip() for k in str(tx.get("trade_currency") or "").upper().split("+")}:
                if cur and cur != own:
                    yield cur, day, [f"{day} {tx.get('action')} {tx.get('symbol')}", a, year(tx)]


def rates_late(cache: Path, settings: Any) -> Dict[str, Any]:
    """{currency: {"to", "published", "day", "rows": [[row, account, year]]}}
    (`day`: the day the source published the rate `published` holds, a
    weekend's or a holiday's the day before's: lib/exchange_rates
    `RateEnds.source`): each converted row of the books (`_converted_rows`)
    whose day is after the last day whose rate work/to_base.csv holds as the
    source's own (`rate_ends`: today before the source publishes, a
    settlement date after today).
    Such a row converted at the last published rate, a figure a later run
    moves: the books are not clean for its year until a run's rates hold the
    day's own (the owner's decision of 2026-12-23, TJ-6213). The run's
    (pipeline/run `_say_rates_after_published`, RATES_LATE_FIELD)."""
    from taxjson.lib.exchange_rates import rate_ends
    cache = Path(cache)
    ends = {c: e for c, e in rate_ends(_rates_text(cache)).items() if e.published}
    found: Dict[str, Any] = {}
    for cur, day, row in _converted_rows(cache, settings) if ends else ():
        end = ends.get(cur)
        if end is not None and day > str(end.published):
            found.setdefault(cur, {"to": end.to_curr, "published": str(end.published),
                                   "day": str(end.source or end.published),
                                   "rows": []})["rows"].append(row)
    for v in found.values():
        v["rows"].sort(key=lambda r: (r[0], r[1]))
    return found


def rates_not_noon(cache: Path, settings: Any) -> Dict[str, Any]:
    """{currency: {"to", "rows": [[row, account, year]]}}: each converted row
    of the books (`_converted_rows`) whose rate in work/to_base.csv (the
    day's, or the latest of the RATE_LOOKBACK_DAYS before it, the
    converter's look-back) stands in for the Bank of Canada's noon rate
    (lib/exchange_rates FOR_NOON): the download of the noon series failed, or
    the run was offline with none cached. The figure is another source's
    until a run has the noon rates, and moves then with no change to the
    inputs: the books are not clean for its year and the ones after (the
    owner's decision of 2026-12-29, TJ-6525). The run's (pipeline/run
    `_say_rates_not_noon`, RATES_NOT_NOON_FIELD)."""
    from datetime import date, timedelta
    from taxjson.lib.base_rates import RATE_LOOKBACK_DAYS
    from taxjson.lib.rate_cache import noon_days
    cache = Path(cache)
    days, to = noon_days(_rates_text(cache))
    found: Dict[str, Any] = {}
    if not any(any(d.values()) for d in days.values()):
        return found

    def stands_in(cur: str, day: str) -> bool:
        try:
            on = date.fromisoformat(day)
        except ValueError:
            return False
        of = days.get(cur) or {}
        used = next((d for k in range(RATE_LOOKBACK_DAYS + 1)
                     if (d := (on - timedelta(days=k)).isoformat()) in of), None)
        return used is not None and of[used]
    for cur, day, row in _converted_rows(cache, settings):
        if stands_in(cur, day):
            found.setdefault(cur, {"to": to[cur], "rows": []})["rows"].append(row)
    for v in found.values():
        v["rows"].sort(key=lambda r: (r[0], r[1]))
    return found


def sheltered_books(accounts: Any) -> FrozenSet[str]:
    """The books in work/ of the project's sheltered accounts (project/
    accounts `AccountSettings.sheltered`) and of their merge (`sheltered`,
    the registered accounts' book, unless a taxable account has that name):
    no filed figure reads a row of theirs (TJ-6213; as lib/readiness says a
    sheltered account's unapplied row, TJ-6125)."""
    from taxjson.project.accounts import typed_accounts
    accts = typed_accounts(accounts)
    return frozenset({n for n, a in accts.items() if a.sheltered}
                     | ({"sheltered"} - {n for n, a in accts.items() if not a.sheltered}))


def rates_after_published(cache: Path, settings: Any, *, later: bool = False,
                          late: Optional[Dict[str, Any]] = None,
                          sheltered: Collection[str] = (), of_sheltered: bool = False
                          ) -> "list[tuple[str, str, str, list[str], str]]":
    """[(currency, the currency it converts to, its last published day, the
    rows dated after it, the day the source published that rate)]: the
    last run's verdict (RATES_LATE_FIELD in its
    list, read as every reader reads it: lib/records `run_doc`; `late`: the
    run's own, `rates_late`, before it writes it; one of another shape, the
    books read again), each row as "<day> <action> <symbol> (<account>)",
    those whose figures land in the project's tax year (`settings`' year)
    or before it (an earlier year's carry into it: the cost a sale reads),
    or with no year read; `later`: those after it. A project with no year:
    every row. A book gone since the run (swept by its commit) gives no row;
    one changed since is not the run's (its own refusal, `stale-gains`), and
    a rates file changed since is `rates-changed`. Those of the project's
    year make the books not clean for it (kind `rates-not-published`, lib/
    checklist `gains_problems`); a later year's are said by the run alone:
    filing an earlier year reads none of them (TJ-6213). The rows of the
    books in `sheltered` (`sheltered_books`) are left out: no filed figure
    reads them; `of_sheltered`: only theirs, of any year, which the run says
    and nothing refuses (TJ-6213, as lib/readiness says a sheltered account's
    unapplied row, TJ-6125)."""
    return [(cur, v["to"], v["published"], rows, v.get("day") or v["published"])
            for cur, v, rows in _scoped_rows(cache, settings, RATES_LATE_FIELD, rates_late, late,
                                             later=later, sheltered=sheltered,
                                             of_sheltered=of_sheltered)]


def rates_without_noon(cache: Path, settings: Any, *, later: bool = False,
                       found: Optional[Dict[str, Any]] = None,
                       sheltered: Collection[str] = (), of_sheltered: bool = False
                       ) -> "list[tuple[str, str, list[str]]]":
    """[(currency, the currency it converts to, the rows converted at a rate
    that stands in for the Bank's noon rate)] (`rates_not_noon`; `found`: the
    run's own, before it writes it), kept, scoped to the project's year and
    split from the sheltered accounts' as `rates_after_published` does: kind
    `rates-not-noon` (lib/checklist `gains_problems`, TJ-6525)."""
    return [(cur, v["to"], rows)
            for cur, v, rows in _scoped_rows(cache, settings, RATES_NOT_NOON_FIELD, rates_not_noon,
                                             found, later=later, sheltered=sheltered,
                                             of_sheltered=of_sheltered)]


def _scoped_rows(cache: Path, settings: Any, field: str,
                 read: "Callable[[Path, Any], Dict[str, Any]]", found: Optional[Dict[str, Any]],
                 *, later: bool, sheltered: Collection[str], of_sheltered: bool
                 ) -> "list[tuple[str, Dict[str, Any], list[str]]]":
    """`rates_after_published`' and `rates_without_noon`'s reading of a run's
    verdict: (currency, its entry, the rows asked for), a currency with none
    left out. `field` of the last run's list, or the books read again
    (`read`) where it is of another shape."""
    from taxjson.project.settings import as_settings
    cache, settings = Path(cache), as_settings(settings)
    year, stored = settings.year, found is None
    if found is None:
        found = _run_doc(cache).get(field) or {}
        if not _late_shape(found, field == RATES_LATE_FIELD):
            found, stored = read(cache, settings), False

    def scoped(y: Optional[int]) -> bool:
        if year is None:
            return not later
        return (y is not None and y > year) if later else (y is None or y <= year)
    out = []
    for cur, v in sorted(found.items()):
        rows = [f"{r} ({a})" for r, a, y in v["rows"]
                if ((a in sheltered) if of_sheltered else (a not in sheltered and scoped(y)))
                and (not stored or (cache / f"{a}_base.json").exists())]
        if rows:
            out.append((cur, v, rows))
    return out


def _late_shape(late: Any, dated: bool = True) -> bool:
    """`late` is RATES_LATE_FIELD as `rates_late` makes it (`dated`), or
    RATES_NOT_NOON_FIELD as `rates_not_noon` does."""
    return isinstance(late, dict) and all(
        isinstance(c, str) and isinstance(v, dict) and isinstance(v.get("to"), str)
        and (isinstance(v.get("published"), str) or not dated) and isinstance(v.get("rows"), list)
        and isinstance(v.get("day", ""), str)
        and all(isinstance(r, list) and len(r) == 3 and isinstance(r[0], str)
                and isinstance(r[1], str) and (r[2] is None or type(r[2]) is int)
                for r in v["rows"])
        for c, v in late.items())


def rates_after_published_text(cur: str, to: str, end: str, rows: "list[str]",
                               day: Optional[str] = None, *,
                               later_than: Optional[int] = None,
                               sheltered: bool = False) -> str:
    """The one line of `rates_after_published`'s finding for a currency:
    the run's warning (pipeline/run `_say_rates_after_published`) and the
    problem `tjs sum`, `tjs checklist` and the filing commands say
    (lib/checklist `gains_problems`, kind `rates-not-published`). `day`,
    the day the source published the rate in force at `end`: named when it
    is another (`end` a weekend or a holiday, which no source publishes on);
    `later_than`, the project's year: the run's line of the rows of later
    years, which filing it reads none of; `sheltered`: the run's line of the
    sheltered accounts' rows, in no filed figure."""
    n = len(rows)
    rate = (f"the last published {cur}->{to} rate, converted at it" if day in (None, end)
            else f"converted at the last published {cur}->{to} rate, {day}'s")
    return (f"{n} row{'' if n == 1 else 's'} dated after {end}, {rate}"
            + ("" if later_than is None else f" (not {later_than}'s)")
            + (" (sheltered: in no filed figure)" if sheltered else ""))


def rates_not_noon_text(cur: str, to: str, rows: "list[str]", *,
                        later_than: Optional[int] = None, sheltered: bool = False) -> str:
    """The one line of `rates_without_noon`'s finding for a currency, said
    where `rates_after_published_text`'s is (kind `rates-not-noon`): the cause
    first (a narrow terminal cuts the end), then the days of the rows, the
    first three when they are more."""
    n, days = len(rows), sorted({r[:10] for r in rows})
    said = ", ".join(days[:3]) + (f" and {len(days) - 3} more day"
                                  + ("" if len(days) == 4 else "s") if len(days) > 3 else "")
    return (f"Bank of Canada noon rate missing: {n} {cur}->{to} row{'' if n == 1 else 's'} "
            f"converted at another rate, dated {said}"
            + ("" if later_than is None else f" (not {later_than}'s)")
            + (" (sheltered: in no filed figure)" if sheltered else ""))


def stale_gains_text(gains: Path) -> str:
    """Why the gains file an account files from (`resolve_gains_files`) is
    not the last full run's, for a message: its wash file's
    (`stale_wash_text`), or that its plain gains file, an account with no wash
    pass, is not the file the run wrote (`written_replaced`: GAINS_REPLACED,
    backlog TJ-6038); "" when it is current."""
    gains = Path(gains)
    if gains.name.endswith("_gains_wash.json"):
        return stale_wash_text(gains)
    return f"{gains.name} {GAINS_REPLACED}" if written_replaced(gains) else ""


def wash_written(cache: Path, account: str) -> Optional[bool]:
    """Whether the last run wrote `account`'s wash-adjusted file
    (`<account>_gains_wash.json`): work/.deps/run.json lists it among that
    run's outputs (pipeline/stage_table `commit_run`; lib/records
    `run_instances`); None, not known, with no such list (the record removed,
    damaged, another format's) or an entry for it that does not name it as
    the account's (TJ-6185)."""
    got = last_listing(Path(cache))
    if got is None:
        return None
    name = f"{account}{_WASHED}"
    if f"work/{name}" not in got:
        return False
    return True if names_book(got, account, name) else None


# The rows of the stage table that write an account's books in work/, by the
# book's suffix (pipeline/stage_table ROWS; held to the table by
# tests/test_stage_table.py): what a listing of one names (`unlisted_books`).
# The books the filing commands and the views read (lib/clean PARTIAL_BOOKS):
# its base book, plain gains and wash-adjusted gains.
BOOK_ROWS: Dict[str, "tuple[str, ...]"] = {
    "_base.json": ("base", "crypto_base"), "_gains.json": ("gains",),
    "_gains_wash.json": ("split", "wash")}
BOOK_SUFFIXES = tuple(BOOK_ROWS)
# What the readers that find books by name leave out (`book_account`): the
# native books' derivatives and the registered accounts' combined book; a
# pass's own files start with a dot.
_NOT_BOOKS = ("_raw_gains.json", "_raw_base_gains.json", "_raw_base.json")


def account_books(cache: Path, account: str) -> "list[str]":
    """The names of `account`'s books (BOOK_SUFFIXES) in `cache` (work/)."""
    return [f"{account}{s}" for s in BOOK_SUFFIXES if (Path(cache) / f"{account}{s}").is_file()]


def book_account(name: str, suffixes: "tuple[str, ...]",
                 got: Optional[Mapping[str, Any]]) -> Optional[str]:
    """The account whose book (of `suffixes`) the work/ file `name` is, as
    every reader that finds books by name takes it (the gains resolver,
    `resolve_gains_files`; the unlisted check, `book_names`), or None: a
    native book's derivative, the registered accounts' combined book, a
    pass's dot-file, a name with no account before its suffix (`_gains.json`),
    or a file the last run's list `got` names as a .tt file's conversion
    (lib/records `lists_conversion`: `<a>_tt_gains.json` from `gains.tt`)
    (TJ-6185)."""
    if name.startswith(".") or name.endswith(_NOT_BOOKS) or name == "sheltered_base.json":
        return None
    suf = next((x for x in suffixes if name.endswith(x)), None)
    if suf is None or not name[:-len(suf)]:
        return None
    from taxjson.lib.records import lists_conversion
    if got is not None and lists_conversion(got.get(f"work/{name}"), name):
        return None
    return name[:-len(suf)]


def account_names(cache: Path, suffixes: "tuple[str, ...]" = BOOK_SUFFIXES, *,
                  listed: Optional[Mapping[str, Any]] = None) -> "list[str]":
    """The accounts, sorted, of the books (`suffixes`) in `cache` (work/)
    that a reader finds by name, whether taxjson.toml names the account or
    not (`book_account`; the list read as lib/records `run_instances` reads
    it, or `listed`: the instances to judge by instead, a run's own before
    it writes them, pipeline/stage_table `ran_now`)."""
    from taxjson.lib.records import run_instances
    try:
        names = sorted(p.name for p in Path(cache).iterdir())
    except OSError:
        return []
    got = listed if listed is not None else run_instances(Path(cache)) if any(
        "_tt_" in n for n in names) else None     # (a conversion's name has it)
    return sorted({a for n in names for a in [book_account(n, suffixes, got)] if a})


def book_names(cache: Path, listed: Optional[Mapping[str, Any]] = None) -> "list[str]":
    """The account names of the books in `cache` (work/) that a reader finds
    by name, whether taxjson.toml names the account or not: a gains or
    wash-adjusted file the gains resolver takes (`resolve_gains_files`, by
    the same `book_account`) and a base book the views take (cli/common's,
    pipeline/run's) (TJ-6185). `listed`: as `account_names`."""
    return account_names(cache, listed=listed)


def names_book(got: Mapping[str, Any], account: str, name: str) -> bool:
    """`got` (lib/records `run_instances`) lists the book `name` of `account`:
    an entry for it that names that account and a row that writes it
    (BOOK_ROWS), as the sweep takes an instance (lib/records `lists_book`,
    held to pipeline/stage_table `derived`)."""
    from taxjson.lib.records import lists_book
    rows = next((r for suf, r in BOOK_ROWS.items() if name == f"{account}{suf}"), ())
    return lists_book(got.get(f"work/{name}"), account, rows)


def last_listing(cache: Path) -> Optional[Dict[str, Any]]:
    """The last run's list (lib/records `run_instances`) as the filing checks
    take it: None, no list, when there is none or it contradicts the checks
    of the run's own passes beside it (LOSS_CHECKS_FIELD): an account's
    tax-year file a pass checked (LOSS_RULE_PASS, a wash-adjusted file) that
    the list does not name as that account's book, so that a list with that
    one entry removed never reads as "the pass wrote no wash file"
    (TJ-6185)."""
    from taxjson.lib.records import run_doc, run_instances
    doc = run_doc(Path(cache))
    got = run_instances(Path(cache), doc)
    checks = doc.get(LOSS_CHECKS_FIELD)
    accounts = checks.get("accounts") if isinstance(checks, dict) else None
    if got is None or not isinstance(accounts, dict):
        return got
    for a, entry in accounts.items():
        tax_year = entry.get("tax_year") if isinstance(entry, dict) else None
        if not isinstance(tax_year, dict) or tax_year.get("check") != LOSS_RULE_PASS:
            continue
        f = tax_year.get("file")
        if not (isinstance(a, str) and isinstance(f, str) and f == f"{a}{_WASHED}"
                and names_book(got, a, f)):
            return None
    return got


def skipped_accounts(cache: Path) -> "list[str]":
    """The accounts the last run skipped for having no input (pipeline/stages
    `_record_skipped_accounts`: work/skipped_accounts.json, read as a regular
    file): every book of one in work/ is unlisted, whatever a list says (a
    full run sweeps the books its list names of such an account, so none it
    built stays: an older list put back names them still, TJ-6185)."""
    from taxjson.lib.records import OK, read_regular
    got = read_regular(Path(cache) / "skipped_accounts.json", keep=True)
    try:
        doc = json.loads(got.data.decode("utf-8")) if got.status == OK and got.data else {}
    except (ValueError, RecursionError):
        doc = {}
    names = doc.get("accounts") if isinstance(doc, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def unlisted_books(cache: Path, accounts: Iterable[str], *,
                   listed: Optional[Mapping[str, Any]] = None) -> Dict[str, "list[str]"]:
    """{account: its books' names} for each account with books in `cache`
    (work/, `account_books`) that the last run's list (work/.deps/run.json:
    pipeline/stage_table `commit_run`, read by lib/records `run_instances`)
    does not name as the account's (`names_book`): that run neither built
    them nor carried them from an earlier run (an older taxjson's books, a
    book put back by hand), and a full run of an account with no input
    leaves them (backlog TJ-6185). The accounts: `accounts` (taxjson.toml's),
    then every other name a reader finds books by (`book_names`: an account
    taxjson.toml no longer names). With no list (none there, damaged,
    another format's) every book is unlisted until a full run writes one.
    `listed`: the instances to judge by instead (the run's own, before it
    writes them: pipeline/stage_table `ran_now`). An account the last run
    skipped for having no input (`skipped_accounts`): every book of it."""
    got = last_listing(Path(cache)) if listed is None else listed
    skipped = set(skipped_accounts(cache))
    names = list(dict.fromkeys(accounts))
    names += [n for n in book_names(cache, listed) if n not in names]
    found: Dict[str, "list[str]"] = {}
    for a in names:
        books = [n for n in account_books(cache, a)
                 if got is None or a in skipped or not names_book(got, a, n)]
        if books:
            found[a] = books
    return found


def no_stage_writes(work: Path, account: str, name: str) -> bool:
    """Whether `name`, a book of `account` in `work` that no run lists, is a
    wash file no stage of this project writes: no record vouches for it,
    and the last run's check of the account is its own, not the pass that
    writes one (`_last_check`: a lone crypto account's). Its cure is to move
    it out (`unlisted_books_do`), and it is that problem alone, never a
    stale wash file too (lib/checklist `gains_problems`, TJ-6185)."""
    return (_last_check(Path(work), account) not in (None, LOSS_RULE_PASS)
            and stray_wash(Path(work) / name))


def _last_check(work: Path, account: str) -> Optional[str]:
    """What the last run's record says checked `account`'s tax-year gains
    (LOSS_CHECKS_FIELD: LOSS_RULE_PASS, the pass that writes its wash file;
    another, no pass of the project writes one), None when it says none."""
    checks = _run_doc(work).get(LOSS_CHECKS_FIELD)
    entry = (checks.get("accounts") or {}).get(account) if isinstance(checks, dict) \
        and isinstance(checks.get("accounts"), dict) else None
    return _entry_check(entry) if isinstance(entry, dict) else None


def unlisted_books_do(root: Path, unlisted: Mapping[str, "list[str]"],
                      configured: Optional[Iterable[str]] = None) -> str:
    """What to do about books no run lists (`unlisted_books`: {account: its
    books}) of the project `root`: no run removes or vouches for them, so the
    export of an account with none put back in its inputs folder, or an
    account taxjson.toml no longer names (not in `configured`, when given)
    named again with its export (the run builds and lists them anew), or the
    books moved out of work/; then a run. A wash-adjusted file of an account
    with its export there that no record shows taxjson wrote (lib/records
    `vouched`: one put there by hand), where the last run's record says no
    pass checked the account's gains (`_last_check`: no pass of the project
    writes its wash file, a crypto account alone): no run lists it, and no
    reader of the run's books reads it (`vouched_gains`), so it is moved
    out of work/ (TJ-6185). Any other book of an account with its export
    there: a full run lists them. The run's warning and the refusals say it
    alike."""
    from taxjson.lib import project_layout as _PL
    from taxjson.lib.rename_migration import _has_inputs
    root = Path(root)
    names = list(unlisted)
    known = set(names if configured is None else configured)

    def folders(of: "list[str]") -> str:
        return ", ".join(_PL.shown(_PL.inputs_dir(root) / a, root) for a in of)
    gone = [a for a in names if a not in known]
    empty = [a for a in names if a in known and not _has_inputs(root, a)]
    parts = ([f"put the account's export back in {folders(empty)}"] if empty else []) + (
        [f"name {', '.join(gone)} in taxjson.toml again with its export in {folders(gone)}"]
        if gone else [])
    washes = [f"work/{n}" for a in names if a not in gone and a not in empty
              for n in unlisted[a] if no_stage_writes(root / "work", a, n)]
    if parts:
        return f"{' and '.join(parts)}, or move the books out of work/, then `tjs run`"
    if washes:
        return (f"move {', '.join(washes)} out of work/ (no stage of this project writes "
                f"{'it' if len(washes) == 1 else 'them'}), then `tjs run`")
    return "a full `tjs run` (no --account) builds and lists them"


def unlisted_books_text(root: Path, unlisted: Mapping[str, "list[str]"],
                        configured: Optional[Iterable[str]] = None) -> str:
    """The text of the problem `unlisted-books` (lib/checklist
    `gains_problems`): the books `unlisted_books` found, and what to do
    (`unlisted_books_do`). With no list of the run's at all, it says so."""
    files = ", ".join(f"work/{n}" for a in unlisted for n in unlisted[a])
    do = unlisted_books_do(root, unlisted, configured)
    if last_listing(Path(root) / "work") is None:
        return (f"books in work/ that no `tjs run` has listed: {files} (its list of the "
                f"books it built, work/.deps/run.json, is missing or damaged) — {do}")
    return (f"books in work/ that the last `tjs run` neither built nor listed: {files} "
            f"(an older taxjson's, or put back by hand) — {do}")


def wash_due(cache: Path, account: str, crypto: bool) -> bool:
    """Whether the taxable account `account` files from its wash-adjusted
    file, so that its plain gains served alone are not the run's books: an
    equity account always (a full run's pass across accounts writes its
    file), a crypto account unless the last run's record says it wrote
    none (`wash_written`: a pass across crypto accounts, the registered
    accounts' book or a move between the person's own accounts checks it;
    one whose own engine pass is the whole check has none). Without a
    record it is not known, so it is due (backlog TJ-6089: a crypto
    account's removed wash file was never asked for, and its plain gains
    were served as clean books, the run's record removed too)."""
    return not crypto or wash_written(cache, account) is not False


def wash_blend(cache: Path, account: str
               ) -> "Optional[tuple[str, list[str]]]":
    """(tag, members) of the run's cross-account pass that wrote
    `account`'s `<acct>_gains_wash.json` (stage_blended_wash_pass: tag
    "blend" for the taxable equity accounts, "cryptoblend" for the
    crypto ones), from the record that pass kept (record_wash_inputs):
    every account whose base and plain gains it read. None when no
    record names such a pass of two or more accounts that includes
    `account` (a single account, a wash file of an older release)."""
    rec = _wash_record(Path(cache) / f"{account}_gains_wash.json")
    if not isinstance(rec, dict) or rec.get("blend") not in (
            "blend", "cryptoblend"):
        return None
    inputs = rec.get("inputs")
    if not isinstance(inputs, dict):
        return None
    # Each member's base AND plain gains: the combined sheltered book
    # (sheltered_base.json) has no gains beside it.
    members = sorted(k[: -len("_base.json")] for k in inputs
                     if k.endswith("_base.json")
                     and f"{k[: -len('_base.json')]}_gains.json" in inputs)
    if account not in members or len(members) < 2:
        return None
    return str(rec["blend"]), members


def _book_accounts(cache: Path) -> "list[str]":
    """The accounts with a plain gains book in `cache`, as
    resolve_gains_files discovers them: `<acct>_gains.json`, never a
    dot-prefixed intermediate or a raw derivative."""
    return sorted(
        f.name[: -len("_gains.json")]
        for f in Path(cache).glob("*_gains.json")
        if not f.name.startswith(".")
        and not f.name.endswith(("_raw_gains.json",
                                 "_raw_base_gains.json")))


def record_wash_inputs(cache: Path, washes: Iterable[Path],
                       inputs: Iterable[Path], *, blend: str,
                       configured: Optional[Iterable[str]] = None) -> None:
    """After a wash pass wrote `washes` from `inputs` (every member's
    base and plain gains, the sheltered book, the loss-override state —
    a missing one recorded as absent), remember what each was built
    from, for stale_wash_inputs: a blended result depends on EVERY
    account in the blend, and `run --account B` rebuilds B without the
    blended pass (GitHub issue #15). `books` is the roster of accounts
    whose books were there when the pass ran (members and not): one
    that appears later (a new account built by `run --account <new>`)
    was not in the blend and makes it stale (2026-10-24 audit D01).
    `configured`: the project's accounts, the only ones the roster
    names: the books of an account taxjson.toml no longer names are
    still there when the pass runs (the run sweeps them later), and
    one named in the roster never made the pass stale once re-added
    and built alone (backlog TJ-4302).
    Kept in each wash file's record (`WASH_FIELD`, lib/records: TJ-1804),
    by the run (under its run lock), owner-only, never through a link,
    when it changed; the record's own fields are the run's to vouch for
    when it completes."""
    from taxjson.lib.records import set_record_field
    cache = Path(cache)
    fps = {Path(p).name: _fingerprint(Path(p)) for p in inputs}
    books = _book_accounts(cache)
    if configured is not None:
        names = set(configured)
        books = [b for b in books if b in names]
    for w in washes:
        w = Path(w)
        set_record_field(w, WASH_FIELD, {"blend": blend, "wash": _fingerprint(w),
                                         "inputs": fps, "books": books})


def stale_wash_inputs(wash: Path) -> "list[str]":
    """The inputs of a `<acct>_gains_wash.json` rebuilt AFTER it — its
    account's plain gains and base book, and the combined sheltered book
    (`run --account <sheltered>` rebuilds sheltered_base.json but skips
    the wash pass, so a registered-account buy that makes a taxable loss
    superficial never reached the served numbers; 2026-09 audit R1-251)
    — and every input of the blend it came from that changed since
    (another taxable account's books after `run --account <other>`:
    GitHub issue #15), from the record the wash pass kept
    (in the wash file's record) — by that record's fingerprints, the account's
    own inputs included, so a rebuild with the same bytes is current.
    A blended result should have had EVERY account in it: an account
    whose books were not there when the pass ran (not in the record's
    `books` roster — a new account, built by `run --account <new>`)
    makes it stale when its base or plain gains are newer (2026-10-24
    audit D01; the roster tells it from a sheltered account rebuilt
    unchanged, which a record without a roster — an older release's —
    reports too, until the next full run). A single-account pass
    (`blend` is the account's own name) depends on no other account. A
    wash file with no record (an older taxjson wrote it) counts its own
    inputs and any other account's base or plain gains newer than
    it (accounts as resolve_gains_files finds them). A wash file its record
    says is not the one the pass wrote (replaced, or restored from a copy:
    `wash_replaced`) is stale itself, [its name]: no file time vouches for
    it (backlog TJ-6000). Empty when the wash file is current. One second of slack
    absorbs filesystem timestamp granularity within one run."""
    wash = Path(wash)
    name = wash.name[: -len("_gains_wash.json")]
    try:
        w = wash.stat().st_mtime
    except OSError:
        return []
    if wash_replaced(wash):
        return [wash.name]
    rec = _wash_record(wash)
    recorded = (rec["inputs"] if isinstance(rec, dict)
                and isinstance(rec.get("inputs"), dict) else None)
    out = []
    for p in (wash.with_name(f"{name}_gains.json"),
              wash.with_name(f"{name}_base.json"),
              wash.with_name("sheltered_base.json")):
        if recorded is not None and p.name in recorded:
            # The record's fingerprint judges the account's OWN inputs
            # too: a no-op `run --account <this>` rewrites them with the
            # same bytes (newer, not changed) — no warning for that.
            if not _matches(recorded[p.name], p):
                out.append(p.name)
            continue
        try:
            if p.stat().st_mtime > w + 1.0:
                out.append(p.name)
        except OSError:
            continue
    if recorded is not None:
        for inp, fp in sorted(recorded.items()):
            if inp not in out and not _matches(fp, wash.with_name(inp)):
                out.append(inp)
        if rec.get("blend") != name:
            # A blended pass: an account the roster lacks is new to the
            # project since the pass, and its books newer than the wash
            # file never went through it (audit D01).
            roster = rec.get("books")
            if isinstance(roster, list) and roster:
                known = {str(b) for b in roster}
            else:
                known = {inp[: -len(suf)] for inp in recorded
                         for suf in ("_gains.json", "_base.json")
                         if inp.endswith(suf)}
            for other in _book_accounts(wash.parent):
                if other == name or other in known:
                    continue
                for p in (wash.with_name(f"{other}_base.json"),
                          wash.with_name(f"{other}_gains.json")):
                    try:
                        if p.name not in out and p.stat().st_mtime > w + 1.0:
                            out.append(p.name)
                    except OSError:
                        continue
        return sorted(out)
    others = sorted(set(_book_accounts(wash.parent)) - {name})
    for other in others:
        for p in (wash.with_name(f"{other}_base.json"),
                  wash.with_name(f"{other}_gains.json")):
            try:
                if p.name not in out and p.stat().st_mtime > w + 1.0:
                    out.append(p.name)
            except OSError:
                continue
    return out


_FULL_HISTORY = "_gains_all.json"
_WASHED = "_gains_wash.json"
_PLAIN = "_gains.json"

# What checked an account's gains file for the superficial-loss /
# wash-sale rule, as the run recorded it (record_loss_checks): the run's
# pass across accounts (the registered accounts' book included), the
# account's own engine pass where that is the whole check, no rule (a
# registered account's own sales, a US crypto account's), or not yet (built
# by `tjs run --account` without the pass, or waiting on elections).
LOSS_RULE_PASS = "pass"
LOSS_RULE_OWN = "own"
LOSS_RULE_NONE = "none"
LOSS_RULE_NOT_YET = "not_yet"
_LOSS_RULES = (LOSS_RULE_PASS, LOSS_RULE_OWN, LOSS_RULE_NONE, LOSS_RULE_NOT_YET)

# The run's record of them, for the tax year's files: a field of its record
# of the last run (work/.deps/run.json, lib/records RUN_FILE;
# pipeline/stage_table `commit_run` keeps it):
#   {"config": sha256 of taxjson.toml as the run read it,
#    "kinds": {<account>: {"taxable": bool, "crypto": bool, "country": str}}
#             (account_kinds: the accounts configured then)
#    "accounts": {<account>: {
#        "tax_year": {"file": "<account>_gains_wash.json", "check": "pass"},
#        "no_inputs_in": [<input folder>, ...]}}}   (an "own" check's only)
LOSS_CHECKS_FIELD = "loss_checks"

# A full-history file (`<account>_gains_all.json`) is no run's: a view
# builds it each time it reads it (cli/common `_gains_all_file`), from the
# books in work/ as they stand, so its check is what THAT build read
# (pipeline/basis_label `build_check`), kept in the file's own record
# (lib/records, as a wash pass's `wash` field is) with the fingerprint of
# the bytes it is true of:
#   {"check": "pass" | "own" | "none" | "not_yet", "of": {size, mtime_ns, sha256}}
# pass: the build blended every taxable account the rule reaches with this
# one, or read the registered accounts' whole book, or both; own: the
# account is alone among them and there is no registered book to read;
# not_yet: the build read only part of what the rule needs.
FULL_HISTORY_CHECK_FIELD = "loss_check"


def record_full_history_check(path: Path, check: str) -> None:
    """Keep what the build of the full-history file `path` checked
    (FULL_HISTORY_CHECK_FIELD), once it is written and vouched for."""
    from taxjson.lib.records import set_record_field
    path = Path(path)
    set_record_field(path, FULL_HISTORY_CHECK_FIELD, {"check": check, "of": _fingerprint(path)})


def forget_full_history_check(path: Path) -> None:
    """The record of the full-history file `path` removed, as far as it can
    be: its check could not be written (record_full_history_check raised),
    and an earlier build's must not stand for bytes this build wrote alike
    (the fingerprint binds the bytes; the check depends on the accounts and
    books of its own build). A record that cannot be removed either is
    left: the command that built the file reads its own word
    (gains_basis_label `built`)."""
    from taxjson.lib.records import record_path
    try:
        record_path(Path(path)).unlink(missing_ok=True)
    except OSError:
        pass


def full_history_check(path: Path) -> str:
    """What the build of the full-history file `path` checked
    (record_full_history_check): not yet when its record says nothing, or
    speaks of other bytes than the file's (never the run's record of the
    tax year's files, never the name: the name is every such file's)."""
    from taxjson.lib.records import read_record
    path = Path(path)
    rec = (read_record(path) or {}).get(FULL_HISTORY_CHECK_FIELD)
    if (isinstance(rec, dict) and rec.get("check") in _LOSS_RULES
            and isinstance(rec.get("of"), dict) and _matches(rec["of"], path)):
        return str(rec["check"])
    return LOSS_RULE_NOT_YET


def no_rule_reaches(kind: Any) -> bool:
    """Whether no superficial-loss / wash-sale rule reaches the sales of an
    account of `kind` (account_kinds' entry): a registered account's own, a
    US crypto account's (pipeline/stages `_wash_flags`). A country that
    cannot be read is no US one: a rule is taken to reach the account."""
    from taxjson.lib.country import CountryError, is_usa
    if not isinstance(kind, Mapping):
        return False
    if not kind.get("taxable"):
        return True
    try:
        return bool(kind.get("crypto")) and is_usa(kind.get("country"))
    except CountryError:
        return False


def account_kinds(accounts: Mapping[str, Any], country: str) -> Dict[str, Dict[str, Any]]:
    """{account: {"taxable", "crypto", "country"}}: what of each configured
    account's type a recorded check depends on (its gains run's flags:
    pipeline/stages `_wash_flags`), from the project's accounts
    (project/accounts `accounts_of`) and country; the record keeps the
    run's, a reader gives today's (pipeline/sanity `loss_check_kinds`)."""
    return {str(n): {"taxable": bool(a.taxable), "crypto": bool(a.crypto),
                     "country": str(country)} for n, a in accounts.items()}


def _run_record(work: Path) -> Path:
    from taxjson.lib.records import DEPS_DIR, RUN_FILE
    return Path(work) / DEPS_DIR / RUN_FILE


def _run_doc(work: Path) -> Dict[str, Any]:
    """The last run's list and its checks, read as every reader reads them
    (lib/records `run_doc`: a regular file only, TJ-6185)."""
    from taxjson.lib.records import run_doc
    return run_doc(Path(work))


def _config_digest(root: Path) -> "Optional[str]":
    from taxjson.lib.project_layout import CONFIG
    from taxjson.lib.records import sha256_file
    return sha256_file(Path(root) / CONFIG)


def _entry_check(entry: Dict[str, Any]) -> Any:
    tax_year = entry.get("tax_year")
    return tax_year.get("check") if isinstance(tax_year, dict) else None


def _recorded_checks(root: Path, kinds: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The record's accounts (None when there is none), as they stand
    with the accounts configured now (`kinds`: account_kinds). A taxjson.toml
    changed since keeps what the record says of a file that is still the
    one served: a pass's check, whatever the account's type is now or
    if it is no longer configured (that file is the pass's, as a stale one
    after `tjs run --account` is; a view of every account reads a removed
    one's books until a run sweeps them), and no rule while the account
    keeps the type and country its file was built under (a registered
    account made taxable has sales a rule reaches that nothing checked);
    an own check while the registered and the crypto accounts are the ones
    the run saw, of the same types (it held for them only); an account no
    longer configured nothing else, one newly configured none yet."""
    rec = _run_doc(Path(root) / "work").get(LOSS_CHECKS_FIELD)
    if not isinstance(rec, dict) or not isinstance(rec.get("accounts"), dict):
        return None
    entries = {a: e for a, e in rec["accounts"].items() if isinstance(e, dict)}
    if rec.get("config") == _config_digest(root):
        return entries
    then: Dict[str, Any] = rec["kinds"] if isinstance(rec.get("kinds"), dict) else {}

    def roster(ks: Mapping[str, Any]) -> Dict[str, Any]:
        return {n: k for n, k in ks.items()
                if isinstance(k, Mapping) and (not k.get("taxable") or k.get("crypto"))}

    own_holds = roster(then) == roster(kinds)
    return {a: e for a, e in entries.items()
            if _entry_check(e) == LOSS_RULE_PASS
            or (a in kinds and ((_entry_check(e) == LOSS_RULE_NONE and then.get(a) == kinds[a])
                                or (_entry_check(e) == LOSS_RULE_OWN and own_holds)))}


def _holds_inputs(folder: Path) -> bool:
    """Whether `folder` holds an export or a .tt file, as the run's input
    listing reads one (pipeline/config `input_files`: any case, never a
    hidden or an Office lock file)."""
    try:
        return any(p.suffix.lower() in (".csv", ".tt")
                   and not p.name.startswith((".", "~$")) for p in folder.iterdir())
    except OSError:
        return False


def _named_checks(root: Path, kinds: Mapping[str, Any]) -> Dict[str, Any]:
    """The tax-year checks the files served in work/ name, where no run
    recorded any (books of an older taxjson, a first run that failed,
    work/.deps/run.json damaged or deleted): an account's
    `<account>_gains_wash.json` is the file a pass across accounts wrote
    (as the label read it before there was a record); no rule for an account
    none reaches (no_rule_reaches, by `kinds`: the accounts configured
    now); any other file, no check yet. An older run's lone Canadian crypto
    account therefore reads "pre-wash" until a run records its own check."""
    out: Dict[str, Any] = {}
    for name, served in resolve_gains_files(Path(root) / "work", None, warn_stale=False).items():
        if no_rule_reaches(kinds.get(name)):
            check = LOSS_RULE_NONE
        elif served.name == f"{name}{_WASHED}":
            check = LOSS_RULE_PASS
        else:
            continue
        out[name] = {"tax_year": {"file": served.name, "check": check}}
    return out


def loss_checks(root: Path, kinds: Mapping[str, Any]) -> Dict[str, Any]:
    """What checked each account's tax-year gains file, as the project's
    last runs recorded it (record_loss_checks), for gains_basis_label, with
    the accounts configured now (`kinds`: account_kinds; with taxjson.toml
    edited since, what still holds: _recorded_checks); with no record, what
    the files served name (_named_checks). An account whose own engine pass
    was the whole check is left out once a registered account's folder it
    read empty holds an input."""
    root = Path(root)
    accounts = _recorded_checks(root, kinds)
    if accounts is None:
        return _named_checks(root, kinds)
    return {a: e for a, e in accounts.items()
            if not any(_holds_inputs(root / str(d)) for d in e.get("no_inputs_in") or ())}


def _check_of(entry: Any, path: Path) -> str:
    """The check `entry` (an account's in loss_checks) records for the
    tax-year file `path`, by name; not yet for a file it does not name
    (another file is served now)."""
    e = entry.get("tax_year") if isinstance(entry, dict) else None
    if isinstance(e, dict) and e.get("file") == path.name and e.get("check") in _LOSS_RULES:
        return str(e["check"])
    return LOSS_RULE_NOT_YET


def record_loss_checks(root: Path, decided: "Mapping[str, Optional[str]]", *,
                       kinds: Mapping[str, Any], full: bool,
                       no_inputs_in: Iterable[str] = ()) -> None:
    """Record what checked each account's tax-year gains file
    (LOSS_CHECKS_FIELD), once a run's passes are done (or the run stopped
    after them): `decided`, the run's word for each account it built
    (LOSS_RULE_PASS, _OWN, _NONE; None: no check this run), `kinds` the
    configured accounts (account_kinds). A check names the file it checked:
    the wash-adjusted file the pass wrote, the plain one an own pass is the
    whole check of, the file served for no rule (a full-history file's
    check is its own build's: record_full_history_check). An account the
    run did not check (None, an account a full run deferred) keeps the
    earlier check while that one's file is still the one served (a stale
    wash-adjusted file, warned: resolve_gains_files), else is not yet
    checked; an account a full run checked never keeps an earlier check
    (one a partial run took from the files' names outlives no full run).
    A full run records its configured accounts; a partial one
    (`tjs run --account`) its own, the others kept as they stand
    (_recorded_checks). The earlier checks, with no record: what the files
    served name (_named_checks), so an older taxjson's full run followed by
    one `tjs run --account` keeps the pass's word for the files that pass
    wrote, for the accounts this run did not check alone. An own check
    holds while the registered accounts' input folders (`no_inputs_in`,
    relative to the project) hold no input. A full run records them again
    once its sweep moved what the run does not build (pipeline/run
    `_record_loss_checks`): the record is of the files as the run leaves
    them (TJ-6221, TJ-6222). Through lib/safe_write, when it changed."""
    from taxjson.lib.records import RECORD_FORMAT
    from taxjson.lib.safe_write import write_changed
    root = Path(root)
    work = root / "work"
    earlier = _recorded_checks(root, kinds)
    named = earlier is None
    if named:
        earlier = _named_checks(root, kinds)
    accounts = {} if full else dict(earlier)
    for name in (list(kinds) if full else list(decided)):
        served = resolve_gains_files(work, name, warn_stale=False).get(name)
        if served is None:
            accounts.pop(name, None)
            continue
        check = decided.get(name)
        meant = {LOSS_RULE_PASS: f"{name}{_WASHED}", LOSS_RULE_OWN: f"{name}{_PLAIN}",
                 LOSS_RULE_NONE: served.name}.get(check or "")
        if meant != served.name:
            # (a check the files' names suggest, or one a partial run saved,
            # never stands in for a run's own word on an account it checked:
            # a wash file put by hand beside a lone crypto account's gains is
            # no pass's; a full run's word on each account is the record's,
            # TJ-6185)
            prior = None if check is not None and (named or full) else earlier.get(name)
            if _check_of(prior, served) != LOSS_RULE_NOT_YET:
                accounts[name] = earlier[name]
                continue
            check = LOSS_RULE_NOT_YET
        entry: Dict[str, Any] = {"tax_year": {"file": served.name, "check": check}}
        if check == LOSS_RULE_OWN:
            entry["no_inputs_in"] = sorted(no_inputs_in)
        accounts[name] = entry
    doc = _run_doc(work) or {"format": RECORD_FORMAT}
    doc[LOSS_CHECKS_FIELD] = {"config": _config_digest(root), "kinds": dict(kinds),
                              "accounts": accounts}
    _run_record(work).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_changed(_run_record(work), json.dumps(doc, indent=1, sort_keys=True) + "\n")


def filed_basis_label(files) -> str:
    """The `basis` of a filed-year lock (cli/file `_close_year`): which
    files the filing read, for check-filed's recompute (bin/taxjson_filed
    `recompute_year`: the registered book for a wash-adjusted one): the
    file names alone, not the views' label of what the run's record says
    is checked (TJ-5473)."""
    return gains_basis_label(files, checks=None)


def _gains_account(name: str) -> str:
    """The account a gains file's name is of (`<account>_gains_wash.json`,
    `_gains_all.json`, `_gains.json`)."""
    for suffix in (_WASHED, _FULL_HISTORY, _PLAIN):
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return name


def gains_basis_label(files, *, checks: Optional[Mapping[str, Any]] = None,
                      built: Optional[Mapping[str, str]] = None) -> str:
    """Human label for which basis a report was computed on, from the
    paths resolve_gains_files returned ({account: path}, or the paths):
    what the superficial-loss / wash-sale rule checked of their sales.
    Printed by the query commands so a user comparing two reports can
    see WHY their totals differ.

    Each file is judged by the check on record for it. A tax-year file:
    `checks` (loss_checks: the run's record, or with none what the files
    served name), by the file the check names (another file: not yet
    checked). A full-history file (`<account>_gains_all.json`, read for a
    window outside the tax year: cli/common._gains_all_file): what its own
    build read, never the tax year's record nor its name, which says
    nothing: a view builds one from whatever books work/ holds. `built`:
    what the builds of this command checked, by resolved path
    (pipeline/run_state `view_checks`): the word for a file the command
    built; the file's record (full_history_check) only for one it did not.
    "wash-adjusted" when the set holds an account a rule reaches
    and every such account's file was checked completely (by the pass
    across accounts, by a full-history build that read all the rule needs,
    or by the account's own engine pass where that is the whole check);
    "pre-wash" otherwise: an account not yet checked (built by `tjs run
    --account` alone, waiting on elections, configured or retyped in
    taxjson.toml since; a full-history build that read part of what the
    rule needs: its rows may still carry the denials that part found), or
    none a rule reaches (a registered account's own sales, a US crypto
    account's). ", full history" is added for full-history files.

    `checks` None (the filed-year lock, which names its files:
    filed_basis_label; `taxjson-harvest` alone): the tax-year file names, as before the
    record: one wash-adjusted file makes the set "wash-adjusted" (TJ-5441,
    TJ-5471, TJ-5473: "denials among taxable accounts" left the
    registered purchase out, and "pre-wash" over a DENIED column that
    showed one read as no rule, backlog TJ-0452)."""
    items = ([(str(a), Path(p)) for a, p in files.items()] if hasattr(files, "items")
             else [(_gains_account(Path(p).name), Path(p)) for p in files])
    full = any(p.name.endswith(_FULL_HISTORY) for _a, p in items)
    if checks is None and not full:
        checked = any(p.name.endswith(_WASHED) for _a, p in items)
    else:
        mine = built or {}
        found = [mine.get(str(p.resolve())) or full_history_check(p)
                 if p.name.endswith(_FULL_HISTORY)
                 else _check_of(checks.get(a), p) if checks is not None
                 else LOSS_RULE_PASS if p.name.endswith(_WASHED) else LOSS_RULE_NOT_YET
                 for a, p in items]
        reached = [c for c in found if c != LOSS_RULE_NONE]
        checked = bool(reached) and all(c in (LOSS_RULE_PASS, LOSS_RULE_OWN) for c in reached)
    label = "wash-adjusted" if checked else "pre-wash"
    return f"{label}, full history" if full else label
