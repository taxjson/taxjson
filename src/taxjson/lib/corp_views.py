"""`tjs spinoffs` and `tjs splits`: every spin-off and every split
or consolidation in the books, with how it was booked and what to check.

Spin-offs (Canada): by default a spin-off is a dividend equal to the fair
market value of the new shares, and that value is also the new shares'
cost (`taxable_deemed_dividend`). The s.86.1 election (`rollover_s_86_1`)
instead splits the parent's cost between the two with no income; for a
foreign parent it is only available for spin-offs on CRA's list and must
be filed with the return (a Canadian parent's butterfly booked the same
way has nothing to file). The command shows the election, the value per share used, what
was booked (income and the new shares' cost, in the base currency), the
broker's own value when it reported one, and flags a zero value.

Splits: the ratio, holdings just before and after, and checks for a
split applied twice (two SPLIT rows for one security close together),
a no-op row, and a ratio that leaves a fractional share.
"""
from __future__ import annotations

import functools
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from taxjson.project.settings import settings_of
from taxjson.project.accounts import accounts_of
from taxjson.lib.corp_actions import (ALLOCATED_BASIS_HINT, SHELTERED_DEFAULT,
                                      declares_zero_value)
from taxjson.lib.country import (CANADA, USA, display_name, home_currency,
                                 settings_country)
from taxjson.lib import project_layout as _PL
from taxjson.lib.account_list import names_of
from taxjson.model import money as M

_FMV_RE = re.compile(r"FMV\s+([\d,]+(?:\.\d+)?)\s+([A-Z]{3})")


class ViewError(ValueError):
    """An input the view cannot read: the command refuses with this one
    line rather than reporting an empty (and wrongly clean) view."""


def pending_next_line(open_n: int, events: int) -> str:
    """The line `tjs elections --pending` ends with (cli/elections
    `_print_pending`), what to do about its `events` pending events, `open_n`
    of them with no election saved (else the saved elections another
    country's rules do not know are what it lists): the checklist's
    elections step shows it, from the two commands' --json (lib/checklist
    `d_elections`, TJ-5676)."""
    if open_n:
        return (f"{open_n} election{'s' if open_n != 1 else ''} pending: "
                f"set each with `tjs elections ACCOUNT --set`, then `tjs run`.")
    if events:
        return "Every pending event has an election saved: run `tjs run` to apply them."
    return ("Replace each of them with `tjs elections ACCOUNT --redo "
            "--event ID`, then run `tjs run`.")


def cash_in_lieu_line(received: float, fraction: float, cash: float,
                      currency: str, paid: str, sold: bool = False,
                      parts=()) -> str:
    """A spin-off's cash in lieu of a fraction, in words: the fraction of
    the new shares the holding was entitled to that was paid in cash,
    and the cash ('' when none was paid). The ratio the broker's row
    gives counts the delivered shares only (backlog TJ-0166), while
    s.86.1 books the fraction with them (CA-CORP-05). `sold`: the
    booking sells the fraction for the cash. `parts`: the event's
    `cash_in_lieu_parts`, [(day, fraction, cash)], when the cash was
    paid on more than one day: each day's cash is named (TJ-5057)."""
    if cash < 0.005:
        return ""
    money = f"{M.shown(cash, 2):,.2f} {currency}".rstrip()
    if len(parts or ()) > 1:
        money += " (" + ", ".join(
            f"{M.shown(c, 2):,.2f} on {d}" if d else f"{M.shown(c, 2):,.2f}"
            for d, _f, c in parts) + ")"
    elif paid:
        money += f" on {paid}"
    if fraction <= 1e-9:
        return f"{money}, for a fraction the export does not size"
    return (f"{fraction:g} of the {received + fraction:g} new shares, "
            f"paid in cash: {money}"
            + (" (booked as their sale)" if sold else ""))


def _event_cil_line(ev, frac: float, cil: float,
                    booked: List[Dict[str, Any]]) -> str:
    """cash_in_lieu_line for a spin-off event and the rows booked for
    it (a sale among them is the fraction's)."""
    return cash_in_lieu_line(
        float(ev.qty_received or 0), frac, cil,
        getattr(ev, "cash_in_lieu_currency", "") or
        getattr(ev, "currency", ""),
        getattr(ev, "cash_in_lieu_date", "") or "",
        sold=any(r.get("action") == "BUYSELL"
                 and float(r.get("quantity") or 0) < 0 for r in booked))


def _event_cil_parts(ev) -> List[Dict[str, Any]]:
    """A spin-off event's cash in lieu by the day it was paid, for the
    view's `cash_in_lieu_parts`: [{date, amount, currency}], [] when it
    was paid on one day (`cash_in_lieu` says it; TJ-5057)."""
    cur = (getattr(ev, "cash_in_lieu_currency", "") or
           getattr(ev, "currency", ""))
    return [{"date": d, "amount": M.shown(c, 2), "currency": cur}
            for d, _f, c in getattr(ev, "cash_in_lieu_parts", None) or ()]


def _parts_text(s: Dict[str, Any]) -> str:
    """'; by day: 12.00 on D1, 14.00 on D2' for a spin-off whose cash in
    lieu was paid on more than one day, else ''."""
    parts = s.get("cash_in_lieu_parts") or []
    if len(parts) < 2:
        return ""
    return "; by day: " + ", ".join(
        f"{p['amount']:,.2f} on {p['date']}" for p in parts)


def _rows(path: Path) -> List[Dict[str, Any]]:
    """The rows of a work/<acct>_base.json. A missing file is an account
    with no books yet; an unreadable or malformed one is refused (it
    used to read as 'No splits in the books', A2-0969). Read with the
    shared work/ reader (json_input.read_work_doc): a row that is not an
    object, or a non-list `transactions`, is refused naming the file and
    the row — such rows were dropped and the view reported clean
    (backlog TJ-0320). A valid empty list is no rows."""
    from taxjson.lib.json_input import InputFileError, read_work_doc, rerun_advice
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return []
    try:
        doc = read_work_doc(path)
    except InputFileError as e:
        raise ViewError(rerun_advice(str(e), " — re-run `tjs run` to rebuild it")) from None
    return list(doc.get("transactions") or [])


def _walked(cache: Path, acct: str,
            rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`rows` (the account's book in work/, `cache`) as the balance walks
    read them: each split copy the engine applied on another copy's
    earlier date (another account's, a registered account's: CA-CORP-12 /
    US-CORP-13) dated on it, as the account's filing books record it
    (`split_dates`, lib/positions_check `engine_split_dates`); the trades
    between are then held through the split, as the engine holds them
    (backlog TJ-6029). The same rows, in the same order."""
    from taxjson.lib.corporate_timeline import at_split_dates
    from taxjson.lib.positions_check import engine_split_dates
    return at_split_dates(rows, engine_split_dates(cache, acct)) or []


def _manifest(root: Path, acct: str) -> Dict[str, Any]:
    """The account's saved elections, read the way `tjs elections` reads
    them (Manifest.load, inputs/<acct>/elections.json — a filed year's
    frozen manifest.json: project_layout.elections_file). A malformed or
    unreadable file is refused with `tjs elections`' one-line error
    (A2-0968): it crashed on a wrong-shape file and read an unreadable
    one as 'no elections'."""
    from taxjson.lib.corp_actions import Manifest, ManifestError
    for p in (_PL.elections_file(_PL.inputs_dir(Path(root)) / acct, root),):
        if not p.exists() and not p.is_symlink():
            continue
        try:
            man = Manifest.load(p)
        except ManifestError as e:
            raise ViewError(str(e)) from None
        except OSError as e:
            raise ViewError(f"cannot read the elections file {p} "
                            f"({e.strerror or e})") from None
        return {eid: {"election": r.election, "hints": dict(r.hints or {}),
                      "summary": r.summary}
                for eid, r in man.records.items()}
    return {}


def _held(rows: List[Dict[str, Any]], sym: str, until: str,
          inclusive: bool) -> float:
    """Shares of `sym` held at the end of trade date `until` (or just
    before it, `inclusive=False`), replayed by THE balance walk the
    [[distributions]] stage uses (lib/unit_balance.balance_on,
    trade-date basis): at one date an opening balance
    first, then a split — effective at the open, whatever clock time
    its row carries — then the day's trades; a rename split carries the
    old symbol's shares to the new one; one split reported twice is ONE
    event per account (CA-CORP-12). The view used to replay by clock
    time, so a noon-stamped split doubled the morning's purchase (audit
    2026-10-24 B05)."""
    from taxjson.lib.unit_balance import balance_on
    if not inclusive:
        rows = [r for r in rows if (r.get("date") or "") < until]
        until = "9999-12-31"
    return balance_on(rows, sym, until, "trade")


def _held_before_split(rows: List[Dict[str, Any]],
                       split: Dict[str, Any], *, clock: bool = False) -> float:
    """Shares of the split row's symbol just before it applies: the
    holding at the start of its day (_held) and what an earlier split
    of that day carried into the symbol — the second link of a same-day
    rename chain, FIRST to SECOND then SECOND to THIRD, held the first
    link's shares and read 0 (backlog TJ-0853). The day's splits are
    taken in the walk's order (balance_on: by clock time, then as the
    books list them; the run lists a chain link by link). `clock` (a US
    project): the rows before it in the US engine's order, which takes
    the day by the clock, so a split stamped 20:25 holds that morning's
    purchase (positions_check `positions_before`; backlog TJ-6029)."""
    from taxjson.lib.unit_balance import balance_on
    if clock:
        from taxjson.lib.positions_check import positions_before
        return positions_before(rows, split, clock=True).get(
            str(split.get("symbol") or ""), 0.0)
    d = split.get("date") or ""
    day = sorted((r for r in rows if r.get("action") == "SPLIT"
                  and (r.get("date") or "") == d),
                 key=lambda r: str(r.get("time") or ""))
    k = next((i for i, r in enumerate(day) if r is split), 0)
    pre = [r for r in rows if (r.get("date") or "") < d] + day[:k]
    return balance_on(pre, split.get("symbol") or "", "9999-12-31",
                      "trade")


_SPIN_BOOKED_RE = re.compile(r"Spinoff\s+(\S+?)\s*\u2192\s*(\S+)")
# The spin-off elections of both countries (corp_actions.RULES_BY_COUNTRY
# keys; each key belongs to one country, so the wording below never mixes
# Canadian and US law).
_FMV_ELECTIONS = {
    "taxable_deemed_dividend": (
        "default treatment: a dividend equal to the new shares' fair "
        "market value, which is also their cost"),
    "taxable_distribution_301": (
        "§301 distribution: income equal to the new shares' fair market "
        "value, which is also their cost"),
}
_ALLOC_ELECTIONS = {
    "rollover_s_86_1": (
        "s.86.1 election: no income; the parent's cost is split between "
        "the two. A foreign parent's: file the election with the return "
        "(the spin-off must be on CRA's list); a Canadian parent's "
        "butterfly or s.86 reorganization has nothing to file"),
    "tax_free_355": (
        "§355 tax-free spin-off: no income; the basis moved to the new "
        "shares is the amount from the company's Form 8937 (§358(b))"),
}
_SPIN_ELECTIONS = tuple(_FMV_ELECTIONS) + tuple(_ALLOC_ELECTIONS)
_SHELTER_WORD = {CANADA: "registered account",
                 USA: "tax-advantaged account (IRA)"}


def _current_events(root: Path, acct: str,
                    extractor_for: Callable[[str], Any]) -> Dict[str, Any]:
    """The corporate-action events the broker extractors find in this
    account's inputs NOW, by event id (the same events `tjs run`
    books). Elections saved under ids no current event has are stale.
    `extractor_for(label)`: a parser's extractor, or None (the caller's:
    the table names the parsers, which lib may not reach; TJ-3517)."""
    import contextlib
    import io
    from taxjson.lib.corp_extract import (extract_events, project_corp_case,
                                          project_corp_renames)
    from taxjson.lib.corp_actions import combine_broker_copies
    out: Dict[str, Any] = {}
    try:
        lines = (root / "work" / f"{acct}_sources.list").read_text(
            encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):       # re-audit A2-0795
        return out
    from taxjson.lib.symbol_codes import SUFFIX
    _codes = root / "work" / f"{acct}{SUFFIX}"
    _codes = _codes if _codes.is_file() else None
    # The run's map: a parent named by a broker code takes its mapped
    # identity, as in the run's ids (backlog TJ-0849).
    renames = project_corp_renames(root)
    case = project_corp_case(root)
    groups: Dict[str, List[Path]] = {}
    for ln in lines:
        kind, _, name = ln.partition("/")
        path = _PL.inputs_dir(root) / acct / name
        if extractor_for(kind) is None or not path.exists():
            continue
        groups.setdefault(kind, []).append(path)
    for kind, paths in groups.items():
        # The run's own extraction (every file of the group as context,
        # broker-account copies combined), so the ids match its books.
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                evs = combine_broker_copies(
                    extract_events(extractor_for(kind), paths, acct,
                                   renames=renames, symbol_codes=_codes,
                                   case=case),
                    stream=io.StringIO())
        except Exception:
            continue
        for ev in evs:
            out[ev.event_id] = ev
    return out


def spinoffs(root: Path, cfg: Dict[str, Any], account: Any = None, *,
             extractor_for: Callable[[str], Any]) -> Dict[str, Any]:
    root = Path(root)
    cache = root / "work"
    settings = settings_of(cfg)
    country = settings_country(settings)
    # The country's currency when base_currency is unset, as run's
    # _base() reads it (re-audit A2-1275: a US view said CAD).
    base_cur = settings.base_currency \
        or home_currency(country)
    shelter_word = _SHELTER_WORD[country]
    from taxjson.lib.corp_actions import RULES_BY_COUNTRY, election_keys
    own_keys = election_keys(country)
    spin_options = [k for k, _ in RULES_BY_COUNTRY[country]["spinoff"].options]
    out: List[Dict[str, Any]] = []
    stale: List[Dict[str, Any]] = []
    for acct, acfg in sorted(accounts_of(cfg).items()):
        if (only := names_of(account)) is not None and acct not in only:
            continue
        if acfg.crypto:
            continue
        sheltered = not acfg.taxable
        rows = _rows(cache / f"{acct}_base.json")
        walked = functools.cache(functools.partial(_walked, cache, acct, rows))  # (once)
        man = _manifest(root, acct)
        events = {k: v for k, v in _current_events(root, acct, extractor_for).items()
                  if v.action_type == "spinoff"}
        by_ev: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            if r.get("corp_event_id") and str(
                    r.get("description") or "").startswith("Spinoff"):
                by_ev.setdefault(r["corp_event_id"], []).append(r)
        live = sorted(set(events) | set(by_ev))
        for eid, rec in sorted(man.items()):
            is_spin = (" spinoff:" in (rec.get("summary") or "")
                       or rec.get("election") in _SPIN_ELECTIONS)
            if is_spin and eid not in live:
                stale.append({"account": acct, "event_id": eid,
                              "summary": rec.get("summary") or ""})
        for eid in live:
            ev = events.get(eid)
            rec = man.get(eid) or {}
            booked = by_ev.get(eid, [])
            parent = child = "?"
            for r in booked:
                m = _SPIN_BOOKED_RE.search(str(r.get("description") or ""))
                if m:
                    parent, child = m.group(1), m.group(2)
                    break
            if ev is not None:
                if parent == "?":
                    parent = ev.source_symbol
                if child == "?":
                    child = ev.target_symbol
            ratio = (f"{ev.ratio:.6g} new per share ({ev.ratio_new:g} for "
                     f"{ev.old_count:g})" if ev else "")
            frac = float(getattr(ev, "fraction_in_lieu", 0) or 0) \
                if ev else 0.0
            cil = float(getattr(ev, "cash_in_lieu", 0) or 0) if ev else 0.0
            if ev and frac > 1e-9 and cil >= 0.005 \
                    and abs(ev.ratio_new - ev.qty_received) < 1e-9 \
                    and ev.ratio_old:
                # The row's ratio counts the delivered shares; the
                # holding was entitled to the fraction too (TJ-0166).
                ent = ev.ratio_new + frac
                ratio = (f"{ent / ev.old_count:.6g} new per share "
                         f"({ent:g} for {ev.old_count:g})")
            cil_text = _event_cil_line(
                ev, frac, cil, by_ev.get(eid, [])) if ev else ""
            broker_fmv = float(getattr(ev, "target_fmv", 0) or 0) or \
                float(getattr(ev, "fmv", 0) or 0) if ev else 0.0
            broker_cur = ((getattr(ev, "target_currency", "") or
                           getattr(ev, "currency", "")) if ev else "")
            # A sheltered account's spin-off booked without asking
            # (CA-CORP-11 / US-CORP-12): no value used, not pending.
            defaulted = not rec and any(
                r.get("corp_election") == SHELTERED_DEFAULT for r in booked)
            hints = rec.get("hints") or {}
            fmv_ps = hints.get("fmv_per_share")
            # The hint is per share in the event's currency (corp_actions
            # ._emit_distribution); the broker's value in its own.
            fmv_cur = (getattr(ev, "currency", "") if ev else "") or base_cur
            # The value the booking used: a positive hint, else the
            # broker's own value (taxable_deemed_dividend defaults to it).
            from_broker = False
            if not fmv_ps and broker_fmv and ev is not None \
                    and ev.qty_received and not defaulted:
                fmv_ps = broker_fmv / ev.qty_received
                fmv_cur = broker_cur or fmv_cur
                from_broker = True
            income = sum(float(r.get("net_amount") or 0) for r in booked
                         if r.get("action") == "DIVIDEND")
            buys = [r for r in booked if r.get("action") == "BUYSELL"
                    and float(r.get("quantity") or 0) > 0]
            new_qty = sum(float(r.get("quantity") or 0) for r in buys)
            new_cost = sum(float(r.get("net_amount") or 0) for r in buys)
            date = booked[0].get("date") if booked else (
                ev.date[:10] if ev else eid[:8])
            now = _held(walked(), child, "9999-12-31", True) if child != "?" else 0.0
            election = (SHELTERED_DEFAULT if defaulted
                        else rec.get("election") or "(none)")
            flags: List[str] = []
            why: List[str] = []
            if sheltered:
                why.append(f"{shelter_word}: no tax effect")
            if election == SHELTERED_DEFAULT:
                why.append("booked without asking: the new shares at $0 "
                           "cost, the parent keeps its cost (the holdings "
                           "view only). Set a value with `tjs elections "
                           f"{acct} --set {eid}=<"
                           f"{'|'.join(spin_options)}>`.")
            elif election != "(none)" and election not in own_keys:
                # Another country's election (a project switched from
                # canada to usa keeps its rollover_s_86_1): `tjs run`
                # refuses it, so it is described as invalid here — never
                # in the other country's law (re-audit A2-0725).
                flags.append("WRONG-COUNTRY")
                why.append(f"{election} is not an election of a "
                           f"{display_name(country)} project — `tjs "
                           f"run` refuses it. Choose one: `tjs elections "
                           f"{acct} --set {eid}="
                           f"<{'|'.join(spin_options)}>`.")
            elif election in _FMV_ELECTIONS:
                why.append(_FMV_ELECTIONS[election])
                if from_broker and declares_zero_value(election, hints):
                    # A saved 0 is "no value given" while the broker
                    # reports one: the broker's value is booked
                    # (corp_actions._emit_distribution). A 0 is what a
                    # user enters when they do not know the value, so
                    # this is the intended booking, not a flag; the
                    # line says why the 0 is not the value used (audit
                    # 2026-10-24 B16). `elections --set` takes no
                    # fmv_per_share for such an event, so no command is
                    # offered.
                    why.append("the saved fmv_per_share=0 is not used: "
                               "a 0 means no value was given, and the "
                               f"broker reported {M.shown(broker_fmv, 2):,.2f} "
                               f"{broker_cur} for the new shares, which "
                               "is the value booked")
                elif not fmv_ps and declares_zero_value(election, hints):
                    # The user's own $0 (a warrant distributed at no
                    # value): answered, not a flag.
                    why.append("booked at the $0 value you declared "
                               "(fmv_per_share=0): no dividend income and "
                               "a $0 cost for the new shares. To change "
                               f"it: `tjs elections {acct} --redo --event "
                               f"{eid}`.")
                elif not fmv_ps and not sheltered:
                    flags.append("ZERO-VALUE")
                    msg = ("booked at $0: no dividend income and a $0 cost "
                           "for the new shares, so a later sale overstates "
                           "the gain by the same amount")
                    if broker_fmv:
                        msg += (f"; the broker reported {M.shown(broker_fmv, 2):,.2f} "
                                f"{broker_cur}")
                    why.append(msg + ". Set it with `tjs elections "
                               f"{acct} --set {eid}={election} "
                               "--hint fmv_per_share=<value>`.")
                elif not fmv_ps:
                    why.append("booked at $0" + (
                        f" (the broker reported {M.shown(broker_fmv, 2):,.2f} "
                        f"{broker_cur})" if broker_fmv else ""))
            elif election in _ALLOC_ELECTIONS:
                why.append(_ALLOC_ELECTIONS[election])
                hint = ALLOCATED_BASIS_HINT[election]
                # The legacy `allocated_acb` key still books an s.86.1.
                given = [hints.get(hint)] + (
                    [hints.get("allocated_acb")]
                    if election == "rollover_s_86_1" else [])
                if not any(given):
                    flags.append("NO-ALLOCATION")
                    why.append("no cost allocated to the new shares "
                               f"({hint}): the parent keeps its whole "
                               "cost and the spin-off's sale books the "
                               "gain. Set it with `tjs elections "
                               f"{acct} --set {eid}={election} --hint "
                               f"{hint}=<amount>`.")
            elif election == "ignore":
                flags.append("IGNORED")
                why.append("ignored: nothing booked; correct only for "
                           "broker noise")
            elif election == "(none)":
                flags.append("PENDING")
                why.append("no election yet: `tjs elections --pending`")
            out.append({
                "account": acct, "sheltered": sheltered, "event_id": eid,
                "date": date, "parent": parent, "child": child,
                "ratio": ratio, "election": election,
                "fmv_per_share": fmv_ps, "value_from_broker": from_broker,
                # The currency of fmv_per_share (backlog TJ-0134: the
                # broker's USD value was labelled CAD).
                "fmv_currency": fmv_cur,
                "cash_in_lieu": cil_text,
                "cash_in_lieu_parts": _event_cil_parts(ev) if ev else [],
                "broker_fmv": broker_fmv,
                "broker_currency": broker_cur, "income": M.shown(income, 2),
                "new_qty": new_qty, "new_cost": M.shown(new_cost, 2),
                "held_now": M.units(now, 6), "currency": base_cur,
                "flags": flags, "why": why})
    out.sort(key=lambda x: (x["date"] or "", x["account"]))
    return {"spinoffs": out, "stale": stale}


def wrong_country_elections(root: Path, cfg: Dict[str, Any]
                            ) -> List[Dict[str, str]]:
    """Saved elections (any corporate action) the project's country does
    not know — e.g. a Canadian rollover_s_86_1 left in a project switched
    to usa. `tjs run` stops on each; `tjs elections --pending` lists
    them so 'No pending elections' never hides one (re-audit A2-0725)."""
    from taxjson.lib.corp_actions import election_keys
    country = settings_country(settings_of(cfg))
    keys = election_keys(country)
    out: List[Dict[str, str]] = []
    for acct in sorted(cfg.get("accounts") or {}):
        for eid, rec in sorted(_manifest(Path(root), acct).items()):
            el = rec.get("election") or ""
            if el and el not in keys:
                out.append({"account": acct, "event_id": eid,
                            "election": el,
                            "summary": rec.get("summary") or ""})
    return out


# How long after a split its fraction's cash in lieu may be paid (the
# spin-off's own window, lib/corp_actions: from the event to 50 days
# after the cash) — a sale of exactly the fraction in that time is it.
CIL_DAYS = 60


def _cil_booked(rows: List[Dict[str, Any]], symbols: Iterable[str],
                day: str, fraction: float,
                short: bool = False) -> Optional[Dict[str, Any]]:
    """The booked close of a split's fraction (cash in lieu): a BUYSELL
    of one of `symbols` selling exactly `fraction` units — buying them,
    for a `short` holding's fraction, which is paid, not received
    (backlog TJ-0678) — dated `day` to CIL_DAYS after it; None when
    there is none (backlog TJ-0445)."""
    try:
        d0 = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return None
    syms = {s for s in symbols if s}
    for r in rows:
        if r.get("action") != "BUYSELL" or r.get("symbol") not in syms:
            continue
        try:
            q = float(r.get("quantity") or 0.0)
            dd = datetime.strptime(str(r.get("date") or "")[:10],
                                   "%Y-%m-%d")
        except (TypeError, ValueError):
            continue
        if ((q > 0 if short else q < 0) and abs(abs(q) - fraction) < 1e-6
                and timedelta(0) <= dd - d0 <= timedelta(days=CIL_DAYS)):
            return r
    return None


def splits(root: Path, cfg: Dict[str, Any],
           account: Any = None,
           window_days: int = 10) -> List[Dict[str, Any]]:
    root = Path(root)
    cache = root / "work"
    out = []
    only = names_of(account)            # None: every account
    # The US engine takes a day by the clock (corporate_timeline
    # 'us_main'), Canada's walk a split at the open (CA-DATE-14).
    clock = settings_country(settings_of(cfg)) == USA
    for acct, acfg in sorted(accounts_of(cfg).items()):
        if only is not None and acct not in only:
            continue
        rows = _rows(cache / f"{acct}_base.json")
        sp = [r for r in rows if r.get("action") == "SPLIT"]
        from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS,
                                                    split_copies)
        # The holdings are walked with each copy on the date the engine
        # applied it (_walked); the row keeps its own date.
        walk = _walked(cache, acct, rows)
        walked_as = {id(a): b for a, b in zip(rows, walk)}
        copies = split_copies(walk, per_account=True)
        for r in sorted(sp, key=lambda r: (r.get("date") or "",
                                           r.get("symbol") or "")):
            sym = r.get("symbol") or ""
            new = (r.get("symbol_new") or "").strip()
            ratio = float(r.get("quantity") or 0.0)
            d = r.get("date") or ""
            w = walked_as.get(id(r), r)
            before = _held_before_split(walk, w, clock=clock)
            # after: the rename target from the split on
            after_sym = new or sym
            # A later copy of an event already applied changes nothing.
            after = (before if id(w) in copies
                     else before * ratio if ratio else before)
            flags: List[str] = []
            why: List[str] = []
            if abs(ratio - 1.0) < 1e-9 and (not new or new == sym):
                flags.append("NO-OP")
                why.append("ratio 1 and no new symbol: changes nothing")
            if abs(ratio) < 1e-12:
                flags.append("ZERO-RATIO")
                why.append("a zero ratio would erase the position")
            if abs(before) > 1e-9 and abs(after - round(after)) > 1e-6 \
                    and abs(before - round(before)) < 1e-9:
                _frac = M.units(abs(after) - int(abs(after)), 9)
                # A short holding's fraction is covered: bought back, its
                # cash paid (backlog TJ-0678).
                _short = after < 0
                _cil = _cil_booked(rows, (after_sym, sym), d, _frac,
                                   short=_short)
                if _cil is not None:
                    # Paid and booked: nothing to expect (backlog
                    # TJ-0445: "need attention" for a booked one).
                    flags.append("CIL")
                    why.append(f"leaves {after:g} shares: the fraction's "
                               f"cash in lieu is booked ({_frac:g} "
                               f"{'bought back' if _short else 'sold'} "
                               f"on {str(_cil.get('date'))[:10]})")
                elif _short:
                    flags.append("FRACTION")
                    why.append(f"leaves {after:g} shares (short): expect "
                               f"to pay cash in lieu for the fraction "
                               f"(booked as a small purchase that covers "
                               f"it)")
                else:
                    flags.append("FRACTION")
                    why.append(f"leaves {after:g} shares: expect cash in "
                               f"lieu for the fraction (booked as a small "
                               f"sale)")
            try:
                dd = datetime.strptime(d, "%Y-%m-%d")
            except ValueError:
                dd = None
            twins, same_event = [], []
            same_applied: List[str] = []    # their dates as walked (_walked)
            if dd:
                for o in sp:
                    if o is r or o.get("symbol") != sym:
                        continue
                    try:
                        od = datetime.strptime(o.get("date") or "",
                                               "%Y-%m-%d")
                    except ValueError:
                        continue
                    if abs((od - dd).days) <= window_days and \
                            abs(float(o.get("quantity") or 0) - ratio) < 1e-6:
                        (same_event if abs((od - dd).days)
                         <= SPLIT_DATE_WINDOW_DAYS
                         else twins).append(o.get("date"))
                        if abs((od - dd).days) <= SPLIT_DATE_WINDOW_DAYS:
                            same_applied.append(str(walked_as.get(id(o), o).get("date") or ""))
            applied = str(w.get("date") or "")
            if applied != d:
                why.append(f"applied on {applied}, another account's copy of "
                           f"the event: held is that day's")
            elif clock and w.get("time") != r.get("time"):
                why.append(f"applied at {w.get('time')}, another account's copy "
                           f"of the event: held is that moment's")
            if same_event:
                # Within the window the copies are ONE event, applied
                # once on the earliest date (split_copies, CA-CORP-12),
                # or another account's earlier copy's.
                flags.append("TWO-SOURCES")
                first = min([applied] + same_applied)
                why.append(f"the same {ratio:g} split of {sym} is also "
                           f"booked on {', '.join(sorted(same_event))}: one "
                           f"corporate event reported by two sources, "
                           f"applied ONCE, on {first}")
            if twins:
                flags.append("TWICE?")
                why.append(f"another {ratio:g} split of {sym} on "
                           f"{', '.join(sorted(twins))}, more than "
                           f"{SPLIT_DATE_WINDOW_DAYS} days apart: both are "
                           f"applied — delete one if it is the same event")
            if re.search(r"\bROC\b|RETURN OF CAPITAL|CASH", str(
                    r.get("description") or ""), re.IGNORECASE):
                why.append("the event also mentions a cash or return-of-"
                           "capital leg: check it is booked")
            if abs(before) < 1e-9:
                why.append("nothing held just before: the split changes "
                           "nothing here")
            out.append({"account": acct,
                        "sheltered": not acfg.taxable,
                        "date": d, "symbol": sym, "new_symbol": new,
                        "ratio": ratio, "held_before": M.units(before, 6),
                        "held_after": M.units(after, 6),
                        "after_symbol": after_sym,
                        "description": (r.get("description") or "")[:160],
                        "flags": flags, "why": why})
    out.sort(key=lambda x: (x["date"], x["account"], x["symbol"]))
    return out


def _hang(d, text: str, indent: str = "", hang: str = "  ") -> None:
    """A paragraph of `d` (lib/out.Doc) with a hanging indent."""
    from taxjson.lib.out import wrap
    for ln in wrap(text, d.w, indent, hang):
        d.line(ln)


def render_spinoffs(doc: Dict[str, Any],
                    width_: Optional[int] = None) -> List[str]:
    """The spin-offs in the house layout (docs/output-style.md), as `tjs journals`
    shows its journals: a table per account (a row per spin-off: its election, the
    value per share used and what was booked, `!` after a flagged one's election), then
    one `- ` item per thing to know about a spin-off (its flags and their reason, its
    cash in lieu); what an election means is
    said once, however many spin-offs took it; the last line says whether any needs
    attention."""
    from taxjson.lib.out import Doc, Verbatim
    items, stale = doc["spinoffs"], doc["stale"]
    d = Doc(f"SPIN-OFFS: {len(items)} in the books" if items else "SPIN-OFFS",
            width_=width_)
    if not items:
        d.blank()
        d.para("None in the books.")
    broker = any(s.get("value_from_broker") and s["fmv_per_share"] for s in items)
    if items:
        d.blank()
        d.legend(f"INCOME and COST (of the NEW shares) in {items[0]['currency']}; "
                 "HELD: the new shares held now.")
        marks = (["* the broker's value."] if broker else []) + (
            ["! flagged: its line below says why."]
            if any(s["flags"] for s in items) else [])
        if marks:
            d.legend(" ".join(marks))
    by_acct: Dict[str, List[Dict[str, Any]]] = {}
    for s in items:
        by_acct.setdefault(s["account"], []).append(s)
    meanings: List[str] = []
    for acct in sorted(by_acct):
        rows = by_acct[acct]
        # (a registered account's "no tax effect": said once, on its heading)
        apart = list(dict.fromkeys(w for s in rows for w in s["why"]
                                   if w.endswith(": no tax effect")))
        d.section(f"ACCOUNT {acct} ({len(rows)})"
                  + "".join(f", {w}" for w in apart))
        body = []
        for s in rows:
            ratio = s["ratio"]
            if "(" in ratio and ratio.endswith(")"):
                ratio = ratio[ratio.rindex("(") + 1:-1]
            value = (f"{M.shown(s['fmv_per_share'], 2):,.2f} "
                     f"{s.get('fmv_currency') or s['currency']}"
                     + ("*" if s.get("value_from_broker") else "")
                     if s["fmv_per_share"] else "0")
            body.append([s["date"], f"{s['parent']} → {s['child']}", ratio,
                         s["election"] + (" !" if s["flags"] else ""),
                         value, f"{M.shown(s['income'], 2):,.2f}",
                         f"{s['new_qty']:g}",
                         f"{M.shown(s['new_cost'], 2):,.2f}",
                         f"{s['held_now']:g}"])
        d.table(["DATE", "PARENT → CHILD", "RATIO", "ELECTION", "VALUE/SHARE",
                 "INCOME", "NEW", "COST", "HELD"], body, aligns="<<<<>>>>>",
                key=(0, 1), indent="  ")
        notes = []
        for s in rows:
            head = (f"{s['date']} {s['parent']} → {s['child']}"
                    + (f" [{', '.join(s['flags'])}]" if s["flags"] else ""))
            if s.get("cash_in_lieu"):
                notes.append(f"{head}: cash in lieu: {s['cash_in_lieu']}"
                             f"{_parts_text(s)}")
            for why in s["why"]:
                if why in apart:
                    continue
                if why in (_FMV_ELECTIONS.get(s["election"]),
                           _ALLOC_ELECTIONS.get(s["election"])):
                    # What the election means: once, however many took it.
                    if (line := f"{s['election']}: {why}") not in meanings:
                        meanings.append(line)
                else:
                    notes.append(f"{head}: {why}")
        if notes:
            d.blank()
            d.items(notes, "  ")
    if meanings:
        d.blank()
        d.items(meanings, "  ")
    n = sum(1 for s in items if set(s["flags"]) - {"TWO-SOURCES"})
    if stale:
        d.blank()
        d.para(f"{len(stale)} saved spin-off election(s) match no event "
               f"in the current inputs (saved by an older version, "
               f"nothing booked):")
        for st in stale:
            d.item(f"{st['account']}: {st['event_id']}  "
                   f"({st['summary']})", "  ")
            d.kv([("remove", Verbatim(f"tjs elections {st['account']} "
                                      f"--reset --event "
                                      f"{st['event_id']}"))], "    ")
    d.blank()
    if items:
        d.para(f"{n} spin-off(s) need attention." if n else
               "Every taxable spin-off is booked with a value.")
    return d.lines()


def render_splits(items: List[Dict[str, Any]],
                  width_: Optional[int] = None) -> List[str]:
    """The splits in the house layout: one line per split (its holdings
    before and after), its notes as `- ` items under it; the last line
    says whether any needs attention."""
    from taxjson.lib.out import Doc
    d = Doc(f"SPLITS AND CONSOLIDATIONS ({len(items)})", width_=width_)
    d.blank()
    if not items:
        d.para("None in the books.")
        return d.lines()
    for s in items:
        tag = f" [{', '.join(s['flags'])}]" if s["flags"] else ""
        ren = f" -> {s['new_symbol']}" if s["new_symbol"] and \
            s["new_symbol"] != s["symbol"] else ""
        kind = ("rename" if abs(s["ratio"] - 1) < 1e-9 and ren else
                "split" if s["ratio"] > 1 else "consolidation")
        _hang(d, f"{s['date']}  {s['account']:<8} {s['symbol']}{ren}  "
               f"{kind} x{s['ratio']:g}  held {s['held_before']:g} -> "
               f"{s['held_after']:g}{tag}", "", "  ")
        d.items(s["why"], "  ")
    n = sum(1 for s in items
            if set(s["flags"]) - {"TWO-SOURCES", "CIL"})
    d.blank()
    d.para(f"{n} split(s) need attention." if n else
           "No split is doubled or empty; each fraction's cash in lieu "
           "is booked." if any("CIL" in s["flags"] for s in items) else
           "No split is doubled, empty or fractional.")
    return d.lines()
