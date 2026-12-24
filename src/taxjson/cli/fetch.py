"""`tjs fetch`: the dispatcher over the installed fetcher plugins (lib/fetchers),
its parser beside it (`register`, after cli/setup's in cli/parser `_GROUPS`)
and the one-line exits when no fetcher can serve (`_no_fetcher_exit`,
`_stale_fetcher_exit`, which cli/main's pre-check of a chain calls too). A
Set up command, moved whole from cli/setup, which had grown past 2,900 lines
(the module cap's margin: tests/features/cli)."""
import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List

from taxjson.lib import out as _out
from taxjson.lib import project_layout as _PL
from taxjson.cli.common import _accounts, _shared_inputs_note
from taxjson.pipeline.config import load_config
from taxjson.pipeline.messages import _die, _die_input, _out_wrap, _PROG, _say
from taxjson.lib.json_contract import said_by
from taxjson.lib.json_out import json_out


def _no_fetcher_exit() -> None:
    """`tjs fetch` with no fetcher plugin installed: one line, exit 2
    (the core ships no broker client; lib/fetchers)."""
    from taxjson.lib.fetchers import INSTALL_HINT
    # One message (one line when captured): the checklist and scripts
    # read a failed command's last line.
    _die_input(f"no fetcher is installed — {INSTALL_HINT}.")


def _stale_fetcher_exit(why: str = "") -> None:
    """`tjs fetch` where the fetcher it needs is a taxjson-fetch of
    another version than this taxjson's (lib/fetchers `mismatched`; never
    loaded): its one line naming the upgrade, after `why` (what needed
    it), exit 2, instead of the ImportError an older one stopped with
    (backlog TJ-2554). Nothing when none is installed."""
    from taxjson.lib.fetchers import mismatched
    stale = mismatched()
    if stale:
        _die_input(f"{why}{stale[0]}.")


def cmd_fetch(args: argparse.Namespace) -> None:
    """`tjs fetch [ACCOUNT ...]`: the thin dispatcher over the
    installed fetcher plugins (entry-point group `taxjson.fetchers`;
    lib/fetchers). Each [accounts.<name>] with a `brokerage` goes to the
    fetcher that serves that brokerage; the core itself holds no broker
    client and reads no credential. `--list` names the installed
    fetchers. Run `tjs run` afterwards (or chain: `tjs fetch
    run`)."""
    from taxjson.lib import fetchers as FP
    found, problems = FP.discover()
    for msg in problems:
        _say("warning", msg, prog=f"{_PROG} fetch")
    doc = _out.Doc(exact=True, width_=0, live=True)
    if getattr(args, "list", False):
        rows = FP.listing()
        # A taxjson-fetch of another version: listed as not loaded, with
        # why (backlog TJ-2554; `not_loaded`, a key only then).
        gone = FP.not_loaded()
        if getattr(args, "json", False):
            json_out({"fetchers": rows, **({"not_loaded": gone} if gone else {})},
                      schema="fetch --list", said=said_by(args))
        elif not rows:
            _stale_fetcher_exit()
            _no_fetcher_exit()
        else:
            for r in rows:
                doc.line(f"{r['name']}"
                         + (f" ({r['distribution']})" if r["distribution"]
                            else "")
                         + f": {', '.join(r['brokerages']) or '-'}")
                if r["description"]:
                    for _ln in _out_wrap(r["description"], indent="  "):
                        doc.line(_ln)
            for g in gone:
                doc.line(f"{g['name']}"
                         + (f" ({g['distribution']})" if g["distribution"]
                            else "") + ": not loaded")
                for _ln in _out_wrap(f"{g['problem']}.", indent="  "):
                    doc.line(_ln)
        return
    if not found:
        _stale_fetcher_exit()
        _no_fetcher_exit()
    chosen = found
    if getattr(args, "fetcher", None):
        chosen = [f for f in found if f.name == args.fetcher]
        if not chosen:
            if any(g["name"] == args.fetcher for g in FP.not_loaded()):
                _stale_fetcher_exit()
            _die(f"no installed fetcher named {args.fetcher!r}",
                 f"Installed: {', '.join(f.name for f in found)}; see "
                 f"`tjs fetch --list`.")
    serves = FP.served_brokerages(chosen)
    root = Path(args.dir).resolve()
    cfg = load_config(root)
    declared = FP.declared_brokerages(cfg)
    if not declared:
        hints = [f.setup_hint for f in chosen if f.setup_hint]
        _die("no account declares a fetch source",
             *(hints or ["Add `brokerage = \"...\"` under "
                         f"[accounts.<name>] in taxjson.toml "
                         f"({', '.join(sorted(serves))})."]))
    accounts_cfg = cfg.get("accounts", {})
    # ACCOUNT ...: space-separated names and comma lists mean the same
    # (`tjs fetch margin,ib` is `tjs fetch margin ib`), in the order given.
    names = _accounts(args, root)
    wanted = list(names) if names is not None else list(declared)
    for a in wanted:
        if a not in declared:
            _die(f"[accounts.{a}] declares no `brokerage`"
                 if a in accounts_cfg else
                 f"no [accounts.{a}] in taxjson.toml")
    if names is None:
        wanted = sorted(wanted)
    by_fetcher: Dict[str, List[str]] = {}
    for a in wanted:
        f = serves.get(declared[a])
        if f is None:
            # The fetcher of another version may be the one it needs.
            _stale_fetcher_exit(f"[accounts.{a}] brokerage {declared[a]!r}: no "
                                f"loaded fetcher serves it, and ")
            _die(f"[accounts.{a}] brokerage {declared[a]!r} has no "
                 f"installed fetcher",
                 f"Served: {', '.join(sorted(serves)) or 'none'}; see "
                 f"`tjs fetch --list`.")
        by_fetcher.setdefault(f.name, []).append(a)
    json_mode = bool(getattr(args, "json", False))
    dry_run = bool(getattr(args, "dry_run", False))
    # TAXJSON_OFFLINE forbids taxjson's network egress, and a fetch IS
    # egress (a dry run too: it still downloads to preview). Refused here,
    # before any plugin runs (security review L6); --list stays allowed.
    from taxjson.lib.offline import ENV_VAR as _OFF_VAR, offline_enabled
    if offline_enabled():
        # One message (one line when captured).
        _die(f"{_OFF_VAR} is set — a fetch downloads from the broker, so "
             f"nothing was fetched; unset it (or set {_OFF_VAR}=0) to "
             f"fetch.")

    def say(msg: str) -> None:
        # Progress lines move to stderr under --json so stdout stays
        # a single machine-readable document. A plugin's `note:` line is
        # shown with its label first (`Info:`, lib/out.labelled).
        from taxjson.lib.out import labelled, show
        stream = sys.stderr if json_mode else sys.stdout
        show([labelled(msg, stream)], stream)

    results: Dict[str, Any] = {}
    for f in chosen:
        accts = by_fetcher.get(f.name)
        if not accts:
            continue
        # Where the downloads and the positions go (lib/project_layout):
        # the shared inputs folder of a multi-year project, the year's
        # holdings folder (one every year shares: the snapshot's file
        # named for its year, lib/holdings_dir).
        from taxjson.lib.holdings_dir import fetch_years
        _hy, _hby = fetch_years(root)
        req = FP.FetchRequest(root=root, work=root / "work", config=cfg,
                              accounts=accts, args=args, say=say,
                              dry_run=dry_run, json=json_mode,
                              inputs=_PL.inputs_dir(root),
                              holdings=_PL.holdings_folder(root),
                              shared_inputs=_PL.shared_inputs(root),
                              holdings_year=_hy, holdings_compared_by=_hby,
                              shared_write=lambda p: _shared_inputs_note(root, p, "tjs fetch"))
        out = f.impl.fetch(req) or {}
        for a, r in out.items():
            results.setdefault(a, {}).update(r or {})
    if json_mode:
        json_out({"accounts": results, "dry_run": dry_run},
                  schema="fetch", said=said_by(args))
    elif not dry_run:
        doc.line("fetch complete: run `tjs run` to rebuild (or chain: "
                 "`tjs fetch run`).")


def _fetch_epilog() -> str:
    """`tjs fetch --help`'s last lines: the loaded fetchers, then each one
    of another version, not loaded (backlog TJ-2554); else the install."""
    from taxjson.lib import fetchers as _FP
    loaded = "; ".join(f"{f.name} ({', '.join(f.brokerages)})"
                       for f in _FP.installed())
    stale = [f"{m}." for m in _FP.mismatched()]
    if not loaded:
        return " ".join(stale) or f"No fetcher is installed: {_FP.INSTALL_HINT}."
    return " ".join([f"Installed fetchers: {loaded}.", *stale]) if stale \
        else f"Installed fetchers: {loaded}"


def _register_fetch(sub: argparse._SubParsersAction) -> None:
    p_fetch = sub.add_parser(
        "fetch",
        help="Download broker activity (taxjson-fetch plugin)",
        description="Download broker activity straight into inputs/ "
                    "through an installed fetcher plugin (taxjson-fetch: "
                    "Questrade REST API, IBKR Flex Web Service), "
                    "configured by `brokerage` under [accounts.<name>]. "
                    "Writes files the existing parsers read; "
                    "hand-exported CSVs keep working side by side.",
        conflict_handler="resolve")
    p_fetch.add_argument("account", nargs="*",
                         metavar="ACCOUNT[,ACCOUNT...]",
                         help="Accounts to fetch, space-separated or as "
                              "a comma list (default: every account "
                              "declaring a `brokerage`)")
    p_fetch.add_argument("--list", action="store_true",
                         help="List the installed fetchers and the "
                              "brokerages each one serves")
    p_fetch.add_argument("--fetcher", metavar="NAME", default=None,
                         help="Use only this installed fetcher "
                              "(default: each account's brokerage "
                              "picks it)")
    p_fetch.add_argument("--json", action="store_true",
                         help="Emit a machine-readable summary "
                              "(files, windows, rows added, activity "
                              "types, overlaps); progress moves to "
                              "stderr")
    p_fetch.add_argument("--dry-run", action="store_true",
                         help="Show what would be written without "
                              "touching inputs/")
    # The fetchers' own options (taxjson-fetch: --year, --days, --from,
    # --refresh-token, --flex-token, --positions, --trim-overlap) come
    # from the installed plugins — looked up only when `fetch` is on
    # the command line, so no other command pays for the scan.
    if "fetch" in sys.argv[1:]:
        from taxjson.lib import fetchers as _FP
        _FP.add_fetcher_arguments(p_fetch)
        p_fetch.epilog = _fetch_epilog()
    p_fetch.set_defaults(func=cmd_fetch, account_list=True)


def register(sub: argparse._SubParsersAction) -> None:
    """This group's command, for the `tjs` parser."""
    _register_fetch(sub)
