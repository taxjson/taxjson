"""Every command that walks the engine again walks it with the run's request
(backlog TJ-5616). `tjs run` hands an account's settings to taxjson-gains as
flags; taxjson-audit, taxjson-explain, taxjson-carryover, taxjson-t1135 and the
US wash radar each built their own request from their own argparse names, and
the audit and the trace had no word for a registered account's book
(`registered_book`).

Here: the engine flags the run builds for an account (lib/engine_flags
`engine_flags`, the one builder of them, backlog TJ-5684: the loss rule and the
registered book; lib/pipeline `option_timing_flags`, `income_dating_flags`; the
missing history, the ALLOWLOSS positions and, in a US project, the filed years'
locks, read from a made-up project folder), parsed by each program's own parser, give the
same walk as taxjson-gains gives the engine: the engine's keywords (lib/pipeline
`engine_keywords`), but for the ones that only add output (`OUTPUT_ONLY_KEYWORDS`:
the traces, the year-end inventory, the cost timeline), and what the request
gives the books before the engine (`prepare_books`: the missing history, the
transfer policy) and after it (the locks). No book is walked there: the engine
call is caught. Synthetic settings only.

A view (taxjson-audit, taxjson-explain) prepares the books as the run does (the
owner's ruling of 2026-12-05, backlog TJ-5690): `walk_engine` gives
`prepare_books` the run's keywords from the one request, but for the one a view
has of its own, by name (`TestTheOneWalk`). A made-up book the run accepts is
walked to one result by both, and one the run refuses is refused by both
(`TestAViewPreparesAsTheRun`); `tjs audit` and `tjs wash-sales --explain` show
the one and say the other, each its own way (`TestTheViewsThroughTheCommands`),
in a view's words: a book given by hand may be a registered account's, which
`--registered-book` says (`TestABookGivenByHand`). The views of one account
walk its pool's book: another account's row stops them
(`TestTheViewsOfOneAccountOfAPool`).

The flags too are one builder's: every call of `engine_flags` in src is listed
with what it leaves out (`CALLERS`), the parts it is built of are called by no
other code but the listed exceptions (`PART_CALLS`), and what a caller leaves
out moves that part of the walk and no other."""
import ast
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taxjson.bin import (taxjson_audit, taxjson_carryover, taxjson_explain, taxjson_gains,
                         taxjson_t1135, taxjson_wash_radar)
from taxjson.lib import pipeline as PL
from taxjson.lib.engine_flags import Book, engine_flags
from taxjson.lib.pipeline import VIEW_REFUSED
from taxjson.model.transaction import TaxTransaction

import _paths
from _qa_project import project, tj
from _support.cli_inproc import tool_inproc

_CA = {"country": "canada", "year": 2025, "option_premium_timing": "grant",
       "option_grant_timing_since": 2024, "option_buyback_loss_superficial": True,
       "transfers_as_acquisitions": True, "corporate_distributions": ["ZZQ.TO"]}
_US = {"country": "usa", "year": 2025, "transfers_as_acquisitions": True,
       "ric_january_dividends": ["ZZQ 2025-01-15"]}
_COUNTRY_FLAGS = {"canada": ["--country", "canada", "--tax-date", "settle"],
                  "usa": ["--country", "usa", "--tax-date", "trade"]}
_LOCK_YEARS = (2023,)
_TMP = None             # a made-up project folder of this module's own
_WORK = None            # its work/: the ALLOWLOSS positions the run wrote
_LOCK_RECORDS = ()      # its filed/2023.json, as the flags name it


def setUpModule():
    global _TMP, _WORK, _LOCK_RECORDS
    _TMP = Path(tempfile.mkdtemp(prefix="taxjson-one-builder-")).resolve()
    _WORK = _TMP / "work"
    (_TMP / "filed").mkdir()
    _WORK.mkdir()
    (_WORK / "loss_overrides.json").write_text(json.dumps({"overrides": [
        {"account": "margin", "date": "2025-03-03", "symbol": "ZZQ.TO", "reason": "made up"}]}),
        encoding="utf-8")
    (_TMP / "filed" / "2023.json").write_text(json.dumps({"year": 2023}), encoding="utf-8")
    _LOCK_RECORDS = (str(_TMP / "filed" / "2023.json"),)


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def _project_flags():
    """The project's files a walk reads: the ALLOWLOSS positions the run wrote
    and the missing history's folder."""
    return ["--loss-overrides", str(_WORK / "loss_overrides.json"),
            "--incomplete-history", str(_TMP)]


def _settings_flags(settings):
    """The project's settings as flags, and nothing of its files."""
    return engine_flags(settings, None, root=None, cache=None, mh=None)


def _run_flags(settings, *, taxable: bool, crypto: bool = False, locks: bool = False):
    """The engine flags `tjs run` gives taxjson-gains for an account of
    `settings` (pipeline/stages `_gains_prepare`, less its output paths):
    lib/engine_flags `engine_flags` for the account, nothing left out (a US
    project's filed years with `locks`: a Canadian one has none)."""
    country = settings["country"]
    return (_COUNTRY_FLAGS[country] + ["--year", str(settings["year"])]
            + engine_flags(settings, Book(taxable, crypto), root=_TMP if locks else None,
                           cache=_WORK, mh=_TMP))


def _walk(req, keywords=None):
    """What can move a figure of a walk with `req`: the engine's keywords
    less the output-only ones, and the request's word to the steps around
    the engine."""
    kw = PL.engine_keywords(req) if keywords is None else keywords
    return dict({k: v for k, v in kw.items() if k not in PL.OUTPUT_ONLY_KEYWORDS},
                _transfers=req.transfers_as_acquisitions, _missing=req.incomplete_history,
                _positions=req.loss_overrides, _locks=(req.locked_years, req.locked_records))


def _parsed(parse, argv):
    with mock.patch.object(sys, "argv", ["prog", *argv]), \
            contextlib.redirect_stderr(io.StringIO()):
        return parse()


def _run_walk(flags):
    """What taxjson-gains (the run) walks with for `flags`."""
    args = _parsed(taxjson_gains._parse_args, [*flags, "book.json"])
    with contextlib.redirect_stderr(io.StringIO()):
        taxjson_gains._timing_default_note(args, "taxjson-gains")
    return _walk(taxjson_gains._request(args))


def _carryover_args(argv):
    parser = taxjson_carryover._carryover_parser()
    taxjson_carryover._carryover_options(parser)
    return parser.parse_args(argv)


def _without(flags, *names):
    """`flags` less the valueless ones a program has no word for: a book it
    walks is a taxable account's unless --registered-book says otherwise, and
    --spot-crypto words a message of the run's, no keyword."""
    return [f for f in flags if f not in names]


def _requests(call, *targets):
    """The requests `call` hands run_gains, which is caught (`targets`: the
    names the program reads it by, lib/pipeline's always)."""
    seen = []

    def _run_gains(_transactions, _sheltered, _affiliated, req, **_kw):
        seen.append(req)
        return {"transactions": [], "summary": {}}
    with contextlib.ExitStack() as stack:
        for target in ("taxjson.lib.pipeline.run_gains", *targets):
            stack.enter_context(mock.patch(target, _run_gains))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        call()
    return seen


class TestAuditAndExplainWalkAsTheRun(unittest.TestCase):
    """taxjson-audit and taxjson-explain: the run's walk for a registered
    account, a taxable one and a US crypto one."""

    CASES = (("a registered account (Canada)", _CA, dict(taxable=False)),
             ("a taxable account (Canada)", _CA, dict(taxable=True)),
             ("a registered account (US)", _US, dict(taxable=False)),
             ("a taxable account (US)", _US, dict(taxable=True)),
             ("a crypto account (US): no wash-sale rule", _US, dict(taxable=True, crypto=True)))

    def test_the_run_walks_a_registered_book_as_one(self):
        got = _run_walk(_run_flags(_CA, taxable=False))
        self.assertIs(got["registered_book"], True)
        self.assertIs(got["detect_wash_sales"], False)
        self.assertNotIn("registered_book", _run_walk(_run_flags(_CA, taxable=True)))

    def test_the_runs_walk_holds_every_input(self):
        # What the comparisons below compare is there to be compared.
        got = _run_walk(_run_flags(_US, taxable=True, locks=True))
        self.assertIs(got["_transfers"], True)
        self.assertEqual(got["_missing"], _TMP)
        self.assertEqual([o["symbol"] for o in got["_positions"]], ["ZZQ.TO"])
        self.assertEqual([o["symbol"] for o in got["loss_overrides"]], ["ZZQ.TO"])
        self.assertEqual(got["_locks"], (_LOCK_YEARS, _LOCK_RECORDS))

    def test_audit(self):
        for label, settings, account in self.CASES:
            with self.subTest(label):
                flags = _run_flags(settings, locks=settings is _US, **account)
                args = taxjson_audit.parse_args(
                    [*_without(flags, "--taxable", "--spot-crypto"), "--base", "book.json"])
                taxjson_gains._timing_default_note(args, "taxjson-audit")
                self.assertEqual(_walk(taxjson_audit._request(args, args.country)),
                                 _run_walk(flags))

    def test_explain(self):
        # (a trace has no post-pass over the filed years: no lock flags)
        for label, settings, account in self.CASES:
            with self.subTest(label):
                flags = _run_flags(settings, **account)
                args = _parsed(taxjson_explain.parse_args,
                               [*_without(flags, "--taxable", "--spot-crypto"), "book.json"])
                taxjson_gains._timing_default_note(args, "taxjson-explain")
                self.assertEqual(_walk(taxjson_explain._request(args)), _run_walk(flags))

    def test_the_backlogs_case_differed_before(self):
        # The request the audit built before had no registered_book (and the
        # rule on, by `not --no-wash`): not the run's walk of such a book.
        old = _walk(PL.GainsRequest(country="canada", tax_date="settle"))
        self.assertNotIn("registered_book", old)
        self.assertNotEqual(old, _run_walk(_run_flags(_CA, taxable=False)))


class TestTheWholeHistoryWalksAsTheRun(unittest.TestCase):
    """taxjson-carryover, taxjson-t1135 and the US wash radar walk the taxable
    books: the run's walk for a taxable account."""

    def _carryover(self, settings, crypto_rows=()):
        args = _carryover_args([*_COUNTRY_FLAGS[settings["country"]],
                                *_settings_flags(settings), *_project_flags()])
        with contextlib.redirect_stderr(io.StringIO()):
            taxjson_gains._timing_default_note(args, "taxjson-carryover")
        locks = (_LOCK_YEARS, _LOCK_RECORDS) if settings is _US else ((), ())
        return _requests(lambda: taxjson_carryover._carryover_gains(
            args, *locks, args.country, [], [], list(crypto_rows)),
            "taxjson.bin.taxjson_carryover.run_gains")

    def test_carryover(self):
        for label, settings in (("Canada", _CA), ("US", _US)):
            with self.subTest(label):
                got = self._carryover(settings)
                self.assertEqual(len(got), 1)
                self.assertEqual(_walk(got[0]), _run_walk(
                    _run_flags(settings, taxable=True, locks=settings is _US)))

    def test_carryover_us_crypto_pass(self):
        got = self._carryover(_US, crypto_rows=[object()])
        self.assertEqual(len(got), 2)
        self.assertEqual(_walk(got[1]), _run_walk(
            _run_flags(_US, taxable=True, crypto=True, locks=True)))

    def test_t1135(self):
        args = taxjson_t1135._parse_args(
            ["--year", "2025", "--tax-date", "settle", *_settings_flags(_CA),
             *_project_flags(), "book.json"])
        timing, income = taxjson_t1135._walk_options(args)
        got = _requests(lambda: taxjson_t1135.full_history_pass(     # (as main hands them on)
            [], [], args.incomplete_history, args.tax_date, timing, income))
        self.assertEqual(len(got), 1)
        self.assertEqual(_walk(got[0]), _run_walk(_run_flags(_CA, taxable=True)))

    def test_the_us_wash_radar(self):
        # The radar is handed the positions; its own pool applies the transfer
        # policy and the missing history, and it has no tax year (no locks).
        positions = PL.engine_request(_parsed(
            taxjson_gains._parse_args,
            ["--country", "usa", *_project_flags(), "book.json"])).loss_overrides
        seen = {}

        class _Rules:
            def compute_gains(self, _transactions, **kw):
                seen.update(kw)
                return {"transactions": [], "summary": {}}
        with mock.patch("taxjson.engine.by_country.get_tax_rules", lambda _c: _Rules()), \
                contextlib.redirect_stderr(io.StringIO()):
            taxjson_wash_radar._us_engine_losses([], [], positions)
        self.assertEqual(seen.pop("sheltered_transactions"), [])
        want = _run_walk(["--country", "usa", "--tax-date", "trade", "--taxable",
                          "--loss-overrides", str(_WORK / "loss_overrides.json")])
        got = {k: v for k, v in seen.items() if k not in PL.OUTPUT_ONLY_KEYWORDS}
        self.assertEqual(got, {k: v for k, v in want.items() if not k.startswith("_")})
        self.assertIs(got["per_account_basis"], True)
        self.assertEqual([o["symbol"] for o in got["loss_overrides"]], ["ZZQ.TO"])


# Every call of `engine_flags` in src: (module, function) -> (the account, and
# what the call names for root, cache, mh and, where given, timing), as written.
# A caller that leaves a part out says so here and at the call; a new caller is
# added to this table.
CALLERS = {
    # tjs run: an account's gains, nothing left out.
    ("pipeline/stages.py", "_gains_prepare"):
        ("c", "root=cache.parent", "cache=cache", "mh=c.mh"),
    # ...its taxable books together (the loss rule said by the stage itself)...
    ("pipeline/stages.py", "_blend_gains_prepare"):
        ("None", "root=cache.parent", "cache=cache", "mh=c.mh"),
    ("pipeline/stages.py", "_wash_prepare"):
        ("None", "root=cache.parent", "cache=cache", "mh=c.mh"),
    # ...and its native books: no loss rule, so no filed year and no position;
    # the missing history is given with --native-books.
    ("pipeline/stages.py", "_native_gains_build"):
        ("None", "root=None", "cache=None", "mh=None"),
    # The full-history build: the account's, nothing left out; a blend's.
    ("cli/common.py", "_gains_all_file"):
        ("Book(is_taxable, is_crypto)", "root=root", "cache=cache", "mh=mh"),
    ("cli/common.py", "_gains_all_blend"):
        ("None", "root=root", "cache=cache", "mh=mh"),
    # tjs wash-sales --explain: a trace shows no filed year's comparison.
    ("cli/explain.py", "_explain_wash_sales"):
        ("None", "root=None", "cache=cache", "mh=_missing_history_arg(root)"),
    # tjs audit: a locked year's own option timing.
    ("cli/explain.py", "common_flags"):
        ("None", "root=root", "cache=root / 'work'", "mh=mh_file", "timing=_timing_flags"),
    # cli/file.py: tjs t1135; the hand-off (no filed year's comparison; the
    # missing history per group). cli/carry_ledger.py: tjs carryover and the
    # ledger close-year reads (its filed years are --filed-lock; TJ-5639).
    ("cli/file.py", "cmd_t1135"):
        ("None", "root=root", "cache=cache", "mh=_missing_history_arg(root)"),
    ("cli/carry_ledger.py", "_carryover_argv"):
        ("None", "root=None", "cache=cache", "mh=_missing_history_arg(root)"),
    ("cli/file.py", "_handoff_gains_flags"):
        ("None", "root=None", "cache=cache", "mh=None"),
    # tjs check-filed: a locked year recomputed with its lock's option timing.
    ("bin/taxjson_filed.py", "_recompute_flags"):
        ("None", "root=cache.parent", "cache=cache", "mh=missing_history_arg(cache.parent)",
         "timing=_lock_timing_flags(settings, year, option_timing)"),
    # tjs find-missing-history's helper run: the settings alone.
    ("cli/books.py", "_gains_suggestions"):
        ("None", "root=None", "cache=None", "mh=None"),
}

# The parts `engine_flags` is built of. Outside lib/engine_flags.py they are
# called only here: (module, function) -> the parts, each with its reason.
PART_NAMES = frozenset({"option_timing_flags", "income_dating_flags", "locked_year_flags",
                        "_loss_override_flags", "wash_flags", "_wash_flags",
                        "registered_flags", "_registered_flags"})
PART_CALLS = {
    # The thin names the stages keep for their readers.
    ("pipeline/stages.py", "_wash_flags"): {"wash_flags"},
    ("pipeline/stages.py", "_registered_flags"): {"registered_flags"},
    # Not a walk's flags: the merge's manifest names the income dating, and
    # taxjson-sum-income takes it as its own flags.
    ("pipeline/stages.py", "_write_source_stamps"): {"income_dating_flags"},
    ("pipeline/stages.py", "_sum_build"): {"income_dating_flags"},
    ("pipeline/stages.py", "_wash_sum_build"): {"income_dating_flags"},
    # The native books' registered flag, beside `engine_flags`' settings.
    ("pipeline/stages.py", "_native_gains_build"): {"_registered_flags"},
    # Which accounts' runs carry the loss rule: a reading, no command.
    ("pipeline/run.py", "_record_loss_checks"): {"_wash_flags"},
    ("pipeline/basis_label.py", "build_check"): {"_wash_flags"},
    # Which locks a US gains run is given: a reading, no command.
    ("lib/checklist.py", "_lock_paths"): {"locked_year_flags"},
    # The US radar's context (its own program and flags, no gains walk).
    ("pipeline/stages.py", "_radar_engine_args"): {"_loss_override_flags"},
    # tjs audit: the project's timing, to say when a lock's differs (the
    # one chosen is handed to `engine_flags` as `timing`).
    ("cli/explain.py", "_audit_flags"): {"option_timing_flags"},
    # tjs check-filed: the same, for the lock's recorded timing.
    ("bin/taxjson_filed.py", "_lock_timing_flags"): {"option_timing_flags"},
}


def _calls(names):
    """{(module, enclosing function): [each call's node]} of the calls of
    `names` in src/taxjson, lib/engine_flags.py aside."""
    root, out = _paths.SRC / "taxjson", {}
    for p in sorted(root.rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        if rel == "lib/engine_flags.py":
            continue

        def visit(node, fn):
            for child in ast.iter_child_nodes(node):
                inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
                if isinstance(child, ast.Call) and (
                        getattr(child.func, "id", None) in names
                        or getattr(child.func, "attr", None) in names):
                    out.setdefault((rel, fn), []).append(child)
                visit(child, inner)
        visit(ast.parse(p.read_text(encoding="utf-8")), "<module>")
    return out


class TestTheFlagsAreOneBuilder(unittest.TestCase):
    """lib/engine_flags `engine_flags` (backlog TJ-5684): the run's flags for
    an account, and every other walk's from the same builder."""

    def test_the_runs_flags_for_each_account(self):
        timing = ["--option-premium-timing", "grant", "--option-grant-since", "2024",
                  "--option-buyback-wash", "--transfers-as-acquisitions"]
        ca_income = ["--corporate-distribution", "ZZQ.TO"]
        us_income = ["--ric-january-dividend", "ZZQ 2025-01-15"]
        locks = ["--locked-year", "2023", "--locked-record", _LOCK_RECORDS[0]]
        files = _project_flags()
        for label, settings, book, want in (
                ("a taxable account (Canada)", _CA, Book(True),
                 ["--taxable"] + timing + ca_income + files),
                ("a registered account (Canada)", _CA, Book(False),
                 ["--registered-book"] + timing + ca_income + files),
                ("a crypto account (Canada): the rule applies", _CA, Book(True, True),
                 ["--taxable"] + timing + ca_income + [files[0], files[1], "--spot-crypto",
                                                       files[2], files[3]]),
                ("a taxable account (US)", _US, Book(True),
                 ["--taxable", "--transfers-as-acquisitions"] + us_income + locks + files),
                ("a crypto account (US): no wash-sale rule", _US, Book(True, True),
                 ["--taxable", "--no-wash", "--transfers-as-acquisitions"] + us_income + locks
                 + [files[0], files[1], "--spot-crypto", files[2], files[3]])):
            with self.subTest(label):
                self.assertEqual(engine_flags(settings, book, root=_TMP, cache=_WORK, mh=_TMP),
                                 want)

    def test_a_stages_context_is_an_account(self):
        from taxjson.pipeline import stage_table as ST
        ctx = ST.StageCtx(work=_WORK, settings=_US, account="coins", crypto=True, taxable=True)
        self.assertEqual(engine_flags(_US, ctx, root=_TMP, cache=_WORK, mh=_TMP),
                         engine_flags(_US, Book(True, True), root=_TMP, cache=_WORK, mh=_TMP))

    def test_what_a_caller_leaves_out_moves_that_part_of_the_walk_alone(self):
        def walk(**kw):
            named = dict(root=_TMP, cache=_WORK, mh=_TMP)
            named.update(kw)
            account = named.pop("account", Book(True))
            return _run_walk(_COUNTRY_FLAGS["usa"] + ["--year", "2025"]
                             + named.pop("own", []) + engine_flags(_US, account, **named))
        full = walk()
        self.assertEqual(full["_locks"], (_LOCK_YEARS, _LOCK_RECORDS))
        for label, kw, moved in (
                ("root=None: no filed years", dict(root=None), {"_locks": ((), ())}),
                ("cache=None: no positions", dict(cache=None), {"_positions": ()}),
                ("mh=None: no missing history", dict(mh=None), {"_missing": None}),
                # (the caller says the loss rule itself)
                ("account=None, --taxable said", dict(account=None, own=["--taxable"]), {}),
                ("timing: other option flags, the transfer policy among them",
                 dict(timing=[]), {"_transfers": False})):
            with self.subTest(label):
                got = walk(**kw)
                want = dict(full, **moved)
                if "_positions" in moved:
                    want.pop("loss_overrides")
                self.assertEqual(got, want)
        # (with no account and no word of the caller's, no loss rule: never the run's walk)
        self.assertIs(walk(account=None)["detect_wash_sales"], False)

    def test_a_locked_years_timing_takes_the_projects_place(self):
        lock = ["--option-premium-timing", "close", "--transfers-as-acquisitions"]
        got = engine_flags(_CA, None, root=None, cache=None, mh=None, timing=lock)
        self.assertEqual(got, lock + ["--corporate-distribution", "ZZQ.TO"])

    def test_every_caller_is_listed_with_what_it_leaves_out(self):
        got = {}
        for where, calls in _calls({"engine_flags"}).items():
            for c in calls:
                self.assertEqual(len(c.args), 2, where)
                got.setdefault(where, []).append(
                    (ast.unparse(c.args[1]), *(f"{k.arg}={ast.unparse(k.value)}" for k in c.keywords)))
        self.assertEqual({k: v for k, v in got.items() if len(v) != 1}, {})
        self.assertEqual({k: v[0] for k, v in got.items()}, CALLERS)
        # No default leaves a part out: each call names root, cache and mh.
        for where, shape in CALLERS.items():
            self.assertEqual([s.split("=")[0] for s in shape[1:4]], ["root", "cache", "mh"], where)

    def test_the_parts_are_called_by_no_other_code(self):
        got = {where: {getattr(c.func, "id", None) or c.func.attr for c in calls}
               for where, calls in _calls(PART_NAMES).items()}
        self.assertEqual(got, PART_CALLS)


class TestTheOneWalk(unittest.TestCase):
    """lib/pipeline `walk_engine`: the run's walk and a view's (taxjson-audit,
    taxjson-explain) are one function. The engine gets the same keywords from
    both, and so does the books' preparation, but for what a view does its own
    way (`VIEW_PREPARES`); a view differs besides in what is said."""

    # What a view prepares its own way: the keyword of `prepare_books`, and the
    # value a view gives it whatever the request says: the run's hint is not
    # said again. Every other keyword is the run's (the owner's ruling of
    # 2026-12-05, backlog TJ-5690), so a view refuses the book the run refuses:
    # a second name here is a new difference between a view's books and the
    # run's.
    VIEW_PREPARES = {"phantom_hint": False}

    def _walk(self, req, *, view):
        seen = {}

        class _Rules:
            emit_replacement_stderr = True

            def compute_gains(self, transactions, **kw):
                seen["engine"] = kw
                return {"transactions": [], "summary": {}}

        def _prepare(t, s, a, **kw):
            seen["prepare"] = kw
            return list(t), list(s), list(a), []

        def _retro(_results, tax_date, locked_years, year, locked_records):
            seen["retro"] = (tax_date, tuple(locked_years), tuple(locked_records))
            sys.stderr.write("note: a filed year's note\n")
        err = io.StringIO()
        with mock.patch.object(PL, "get_tax_rules", lambda _c: _Rules()), \
                mock.patch.object(PL, "prepare_books", _prepare), \
                mock.patch.object(PL, "place_retro_wash_adjustments", _retro), \
                contextlib.redirect_stderr(err):
            walk = PL.walk_engine([], [], [], req, view=view, unconverged='caller')
        return seen, err.getvalue(), walk

    def _request(self, settings, **named):
        args = _parsed(taxjson_gains._parse_args,
                       [*_run_flags(settings, taxable=True, locks=True), "book.json"])
        return PL.engine_request(args, **named)

    def test_the_engine_gets_the_same_keywords_from_the_run_and_a_view(self):
        for settings in (_CA, _US):
            with self.subTest(settings["country"]):
                req = self._request(settings)
                run, _, _ = self._walk(req, view=False)
                view, _, walk = self._walk(req, view=True)
                self.assertEqual(view["engine"], run["engine"])
                self.assertEqual(view["engine"], dict(PL.engine_keywords(req),
                                                      sheltered_transactions=[],
                                                      affiliated_transactions=[]))
                self.assertEqual(walk.results, {"transactions": [], "summary": {}})

    def _prepared(self, req, *, view):
        """The keywords the walk gives `prepare_books` (the list the netted
        moves are collected in is the walk's own, in both)."""
        seen, _, walk = self._walk(req, view=view)
        self.assertIs(seen["prepare"].pop("moves_out"), walk.netted_moves)
        return seen["prepare"]

    def _every_word_off_its_default(self, **named):
        """A request whose every field `prepare_books` is given is off its
        default (but `phantom_hint`, the caller's)."""
        args = _parsed(taxjson_gains._parse_args, [
            *_COUNTRY_FLAGS["usa"], "--year", "2025", "--native-books",
            *engine_flags(_US, Book(True, True), root=_TMP, cache=_WORK, mh=_TMP), "book.json"])
        req = PL.engine_request(args, **named)
        for field, default in (("spot_crypto", False), ("native_books", False), ("year", None),
                               ("transfers_as_acquisitions", False), ("taxable", False),
                               ("incomplete_history", None)):
            self.assertNotEqual(getattr(req, field), default, field)
        return req

    def _view_requests(self):
        """(label, request): the run's for a taxable and a registered book of
        each country, one with every word off its default, and the views' own
        (taxjson-audit's and taxjson-explain's `_request`)."""
        for settings in (_CA, _US):
            for taxable in (True, False):
                flags = _run_flags(settings, taxable=taxable, locks=settings is _US)
                yield (f"the run's request, {settings['country']}, taxable={taxable}",
                       PL.engine_request(_parsed(taxjson_gains._parse_args,
                                                 [*flags, "book.json"])))
                own = _without(flags, "--taxable", "--spot-crypto")
                args = taxjson_audit.parse_args([*own, "--base", "book.json"])
                taxjson_gains._timing_default_note(args, "taxjson-audit")
                yield (f"taxjson-audit's, {settings['country']}, taxable={taxable}",
                       taxjson_audit._request(args, args.country))
                args = _parsed(taxjson_explain.parse_args, [
                    *_without(_run_flags(settings, taxable=taxable), "--taxable",
                              "--spot-crypto"), "book.json"])
                taxjson_gains._timing_default_note(args, "taxjson-explain")
                yield (f"taxjson-explain's, {settings['country']}, taxable={taxable}",
                       taxjson_explain._request(args))
        yield "every word off its default", self._every_word_off_its_default()
        yield "...and the hint off", self._every_word_off_its_default(phantom_hint=False)

    def test_a_view_prepares_the_books_with_the_runs_keywords(self):
        # From one request, the view's keywords are the run's, apart from the
        # named view difference; that one has the view's value whatever the
        # request says, and the run's is the request's.
        n = 0
        for label, req in self._view_requests():
            with self.subTest(label):
                run, view = self._prepared(req, view=False), self._prepared(req, view=True)
                self.assertEqual(sorted(view), sorted(run))
                self.assertEqual({k: v for k, v in view.items() if k not in self.VIEW_PREPARES},
                                 {k: v for k, v in run.items() if k not in self.VIEW_PREPARES})
                self.assertEqual({k: view[k] for k in self.VIEW_PREPARES}, self.VIEW_PREPARES)
                self.assertEqual({k: run[k] for k in self.VIEW_PREPARES},
                                 {"phantom_hint": req.phantom_hint})
                # (the book is prepared as the account it is: a view's too)
                self.assertIs(view["taxable"], req.taxable)
                n += 1
        self.assertEqual(n, 14)

    def test_a_view_prepares_the_books_with_every_word_of_the_request(self):
        # Each keyword, exactly: none reads as its default in a view (before
        # the ruling a view named five and left the rest at their defaults:
        # no base currency, no year, a book never taxable).
        view = self._prepared(self._every_word_off_its_default(), view=True)
        self.assertEqual(view, dict(
            taxable=True, incomplete_history=_TMP, phantom_hint=False, spot_crypto=True,
            base_currency="USD", country="usa", transfers_as_acquisitions=True, year=2025,
            native_books=True))

    def test_there_is_one_call_of_prepare_books_in_the_walk(self):
        # One preparation, not one for a view and one for the run: the walk
        # names `prepare_books` once, and every keyword of it is written at
        # that call (no `**`), the one a view has of its own among them.
        tree = ast.parse(Path(PL.__file__).read_text(encoding="utf-8"))
        walk, = [n for n in ast.walk(tree)
                 if isinstance(n, ast.FunctionDef) and n.name == "walk_engine"]
        calls = [n for n in ast.walk(walk) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", None) == "prepare_books"]
        self.assertEqual(len(calls), 1)
        names = [k.arg for k in calls[0].keywords]
        self.assertNotIn(None, names)
        self.assertEqual(sorted(names), sorted([
            "taxable", "incomplete_history", "spot_crypto", "base_currency", "country",
            "transfers_as_acquisitions", "moves_out", "year", "native_books",
            *self.VIEW_PREPARES]))
        # ...and `view` is read in that one alone: nothing else of the
        # preparation (what is refused, what is netted) knows of a view.
        reads = {k.arg for k in calls[0].keywords
                 if any(isinstance(n, ast.Name) and n.id == "view" for n in ast.walk(k.value))}
        self.assertEqual(reads, set(self.VIEW_PREPARES))

    def test_the_runs_walk_prepares_the_books_with_every_word_of_the_request(self):
        # Each keyword the run's walk gives `prepare_books`, exactly, from a
        # request whose every such field is off its default: one dropped
        # (the year the openings are sized to, the native books' symbols)
        # would read as the default with no error.
        req = self._every_word_off_its_default(phantom_hint=False)
        self.assertIs(req.phantom_hint, False)
        run = self._prepared(req, view=False)
        self.assertEqual(run, dict(
            taxable=True, incomplete_history=_TMP, phantom_hint=False, spot_crypto=True,
            base_currency="USD", country="usa", transfers_as_acquisitions=True, year=2025,
            native_books=True))
        # (Canada's home currency; a registered book is prepared as one)
        args = _parsed(taxjson_gains._parse_args, [*_run_flags(_CA, taxable=False), "book.json"])
        run, _, _ = self._walk(PL.engine_request(args), view=False)
        self.assertEqual((run["prepare"]["base_currency"], run["prepare"]["taxable"],
                          run["prepare"]["phantom_hint"]), ("CAD", False, True))

    def test_the_filed_years_are_compared_in_both_and_a_view_says_no_note(self):
        req = self._request(_US)
        want = ("trade", _LOCK_YEARS, _LOCK_RECORDS)
        run, said, _ = self._walk(req, view=False)
        self.assertEqual(run["retro"], want)
        self.assertIn("a filed year's note", said)
        view, said, _ = self._walk(req, view=True)
        self.assertEqual(view["retro"], want)
        self.assertEqual(said, "")
        # Canada: no such pass.
        self.assertNotIn("retro", self._walk(self._request(_CA), view=True)[0])

    def test_audit_and_explain_copy_no_step_of_the_walk(self):
        # Each takes the engine's result from `walk_engine`, and names none of
        # its steps (the audit said `prepare_books`, `apply_roc_record_dates`,
        # `compute_gains` and `place_retro_wash_adjustments` itself; the trace
        # the first three, backlog TJ-5684).
        steps = {"prepare_books", "apply_roc_record_dates", "compute_gains", "engine_keywords",
                 "place_retro_wash_adjustments", "get_tax_rules"}
        for mod in (taxjson_audit, taxjson_explain):
            tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
            named = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} \
                | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertEqual(named & steps, set(), mod.__name__)
            self.assertIn("walk_engine", named, mod.__name__)
            # ...and each says the walk's refusal in a view's words, with the
            # views' one code (`refuse_view`: `view_refusal_text`, VIEW_REFUSED;
            # TJ-5645).
            self.assertIn("refuse_view", named, mod.__name__)


def _row(date_, qty, action="TRANSFER", net=0.0, symbol="QZA.TO", account="margin"):
    """A made-up row of a book (its id from its place: the date, the units)."""
    return TaxTransaction(action=action, date=date_, date_settle=date_, time="10:00:00",
                          symbol=symbol, quantity=float(qty), price=0.0, net_amount=float(net),
                          currency="CAD", account=account, id=f"{action}-{date_}-{qty}")


def _two_moves_around_a_sale():
    """A taxable account's book the run accepts: a purchase, then two custody
    moves that each cancel out (out and back in), 28 days apart, a sale between
    them, 50 days from the first transfer row to the last, and a later sale.
    The run drops the four transfer rows (a trade between two moves ends a
    cluster: each nets on its own)."""
    return [_row("2025-01-02", 100, "BUYSELL", -4000.0),
            _row("2025-03-04", -100, net=4500.0), _row("2025-03-06", 100, net=-4500.0),
            _row("2025-03-12", -20, "BUYSELL", 900.0),
            _row("2025-04-03", -80, net=3600.0), _row("2025-04-23", 80),
            _row("2025-09-16", -30, "BUYSELL", 1500.0)]


def _shape(rows):
    return [(t.date, t.action, t.type, t.quantity) for t in rows]


class TestAViewPreparesAsTheRun(unittest.TestCase):
    """One trade gives one figure in the run and in a view (the owner's ruling
    of 2026-12-05, backlog TJ-5690). A view prepared a taxable book as a book
    never refused, which is a registered account's preparation: there the
    account's own trades end no transfer cluster, so two custody moves around
    a sale were one cluster, too long to net, and the view booked the four rows
    as sales and purchases at the rows' values. The run had dropped them: the
    audit showed two dispositions the books do not have and other gains for the
    real sales, and failed its tie-out. And the book the run refuses (TRANSFER
    rows left in a taxable book) got figures from a view, by the registered
    rule: the run gives it none, so a view gives none. Made-up rows (QZA.TO)."""

    REQUEST = dict(country="canada", taxable=True)

    def _walk(self, rows, *, view, **named):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            walk = PL.walk_engine(rows, [], [], PL.GainsRequest(**dict(self.REQUEST, **named)),
                                  view=view, unconverged=PL.UNCONVERGED_CALLER)
        return walk, err.getvalue()

    def _refused(self, rows, *, view, **named):
        """The refusal's text of a walk that the preparation stops."""
        with self.assertRaises(PL.TransferValidationError) as stopped:
            self._walk(rows, view=view, **named)
        return str(stopped.exception)

    def test_the_preparation_of_a_book_the_run_accepts_is_the_runs(self):
        run, said_run = self._walk(_two_moves_around_a_sale(), view=False)
        view, said_view = self._walk(_two_moves_around_a_sale(), view=True)
        self.assertEqual(_shape(run.books[0]), [("2025-01-02", "BUYSELL", "", 100.0),
                                                ("2025-03-12", "BUYSELL", "", -20.0),
                                                ("2025-09-16", "BUYSELL", "", -30.0)])
        self.assertEqual([t.to_dict() for t in view.books[0]],
                         [t.to_dict() for t in run.books[0]])
        self.assertEqual(view.books[1:], run.books[1:])
        # ...and what a view says of the rows is what the run says, in the
        # run's words.
        note = "auto-dropped 4 self-cancelling TRANSFER row(s) (net-zero, no intervening sell)"
        self.assertIn(note, said_run)
        self.assertIn(note, said_view)
        self.assertNotIn("rewrote", said_view)
        # Before: a registered account's preparation of the same rows (a
        # view's `taxable=False`), which keeps all four and books them.
        with contextlib.redirect_stderr(io.StringIO()):
            old = PL.prepare_books(_two_moves_around_a_sale(), taxable=False,
                                   phantom_hint=False, country="canada")
        self.assertEqual([t.date for t in old[0] if t.type == "transfer_rewrite"],
                         ["2025-03-04", "2025-03-06", "2025-04-03", "2025-04-23"])

    def test_one_trade_gives_one_figure_in_the_run_and_a_view(self):
        run, _ = self._walk(_two_moves_around_a_sale(), view=False)
        view, _ = self._walk(_two_moves_around_a_sale(), view=True)
        figures = [(g["date"], g["symbol"], g["qty"], g["cost"], g["proceeds"], g["gain"])
                   for g in run.results["transactions"]]
        # 20 of the 100 bought at 40.00 sold for 900.00, then 30 for 1500.00.
        self.assertEqual(figures, [("2025-03-12", "QZA.TO", 20.0, 800.0, 900.0, 100.0),
                                   ("2025-09-16", "QZA.TO", 30.0, 1200.0, 1500.0, 300.0)])
        self.assertEqual(view.results["transactions"], run.results["transactions"])
        self.assertEqual(view.results["summary"], run.results["summary"])
        self.assertEqual([t.to_dict() for t in view.books[0]],
                         [t.to_dict() for t in run.books[0]])

    def test_a_view_refuses_the_book_the_run_refuses(self):
        # A transfer out that nothing cancels: the run stops, and so does a
        # view, on the same row in the same words (a view rewrote the row as
        # a sale and went on).
        def rows():
            return [*_two_moves_around_a_sale(), _row("2025-10-01", -10, net=500.0)]
        run = self._refused(rows(), view=False)
        self.assertIn("taxable account margin: its input holds 1 TRANSFER row(s). TRANSFER is "
                      "not allowed in taxable accounts", run)
        self.assertIn("2025-10-01  QZA.TO", run)
        self.assertEqual(self._refused(rows(), view=True), run)

    LISTED = "  2025-10-01  QZA.TO            qty=   -10.0  account=margin"

    def test_a_views_words_for_the_refusal_are_read_from_its_record(self):
        # The walk raises the run's refusal for a view too. A view's tool
        # says it in words of its own: it reads a book as a taxable
        # account's unless --registered-book says otherwise, and cannot know
        # which it was given. They come from what the refusal recorded (how
        # many rows, their accounts, the rows as listed), never from its text.
        rows = [*_two_moves_around_a_sale(), _row("2025-10-01", -10, net=500.0)]
        with self.assertRaises(PL.TransferValidationError) as stopped:
            self._walk(rows, view=True)
        err = stopped.exception
        self.assertEqual(err.left, PL.TransfersLeft(1, ["margin"], self.LISTED))
        # The run's message, for `tjs run` and taxjson-gains: what it was.
        self.assertEqual(str(err), (
            "taxable account margin: its input holds 1 TRANSFER row(s). TRANSFER is not "
            "allowed in taxable accounts — replace each with the actual buy/sell history "
            "that established the position (standalone `taxjson-gains`: drop --taxable for "
            "a sheltered book).\n" + self.LISTED))
        self.assertEqual(PL.view_refusal_text(err, "taxjson-audit"), (
            "the book holds 1 TRANSFER row(s) (account margin). TRANSFER is not allowed in "
            "a taxable account's book: `tjs run` stops on it — replace each with the actual "
            "buy/sell history that established the position (standalone `taxjson-audit`, a "
            "registered account's book: pass --registered-book).\n" + self.LISTED))
        # Rows of no account: none is named.
        nameless = PL.TransferValidationError("m", left=PL.TransfersLeft(2, [], "  rows"))
        self.assertTrue(PL.view_refusal_text(nameless, "taxjson-explain").startswith(
            "the book holds 2 TRANSFER row(s). TRANSFER is not allowed"))
        # Any other refusal of the walk is said in its own text.
        self.assertIsNone(PL.TransferValidationError("another refusal").left)
        self.assertEqual(PL.view_refusal_text(PL.TransferValidationError("another refusal"),
                                              "taxjson-audit"), "another refusal")
        self.assertEqual(PL.view_refusal_text(ValueError("a date"), "taxjson-explain"), "a date")

    def test_a_views_words_name_every_account_whose_rows_are_left(self):
        # A merged book of two taxable accounts, a TRANSFER row left in each
        # (the audit of one account walks the pooled book): both are named.
        rows = [_row("2025-01-02", 100, "BUYSELL", -4000.0),
                _row("2025-01-03", 60, "BUYSELL", -2400.0, account="second"),
                _row("2025-10-01", -10, net=500.0),
                _row("2025-11-05", 7, net=-350.0, account="second")]
        with self.assertRaises(PL.TransferValidationError) as stopped:
            self._walk(rows, view=True)
        err = stopped.exception
        self.assertEqual((err.left.count, err.left.accounts), (2, ["margin", "second"]))
        self.assertEqual(err.left.listing.count("\n"), 1)
        self.assertTrue(str(err).startswith(
            "taxable account margin, second: its input holds 2 TRANSFER row(s). "))
        self.assertTrue(PL.view_refusal_text(err, "taxjson-audit").startswith(
            "the book holds 2 TRANSFER row(s) (account margin, second). TRANSFER is not "
            "allowed in a taxable account's book: "))

    def test_the_record_lists_the_rows_as_the_message_does(self):
        # More than five rows: the first five and "(+N more)", in both.
        rows = [_row("2025-01-02", 100, "BUYSELL", -4000.0),
                *(_row(f"2025-10-{d:02d}", -1, net=50.0) for d in range(1, 8))]
        with self.assertRaises(PL.TransferValidationError) as stopped:
            self._walk(rows, view=False)
        left = stopped.exception.left
        self.assertEqual((left.count, left.accounts), (7, ["margin"]))
        self.assertEqual(left.listing.count("\n"), 5)
        self.assertTrue(left.listing.endswith("\n  (+2 more)"))
        self.assertTrue(str(stopped.exception).endswith("book).\n" + left.listing))

    @staticmethod
    def _a_move_with_a_trade_on_its_arrival_day():
        return [_row("2025-01-02", 100, "BUYSELL", -4000.0),
                _row("2025-03-04", -100, net=4500.0),
                _row("2025-03-06", 5, "BUYSELL", -225.0), _row("2025-03-06", 100, net=-4500.0)]

    def test_a_move_the_run_does_not_net_stops_a_view_too(self):
        # A taxable book's move with a trade on a leg's own day: the run does
        # not net it, and stops. A view netted it, as a registered account's
        # preparation does, and showed figures for a book the run gave none.
        rows = self._a_move_with_a_trade_on_its_arrival_day
        run = self._refused(rows(), view=False)
        self.assertIn("its input holds 2 TRANSFER row(s)", run)
        self.assertEqual(self._refused(rows(), view=True), run)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            old = PL.prepare_books(rows(), taxable=False, phantom_hint=False, country="canada")
        self.assertEqual([t.action for t in old[0]].count("TRANSFER"), 0)
        self.assertIn("auto-dropped 2 self-cancelling TRANSFER row(s) (net-zero custody moves)",
                      said.getvalue())

    def test_a_registered_book_is_prepared_as_one_by_both(self):
        # --registered-book: the request's `taxable` is False for the run and
        # for a view, and the account's own trades end no cluster in either.
        rows = self._a_move_with_a_trade_on_its_arrival_day
        named = dict(taxable=False, registered_book=True)
        run, said_run = self._walk(rows(), view=False, **named)
        view, said_view = self._walk(rows(), view=True, **named)
        self.assertEqual([t.to_dict() for t in view.books[0]],
                         [t.to_dict() for t in run.books[0]])
        self.assertEqual([t.action for t in run.books[0]].count("TRANSFER"), 0)
        self.assertIn("(net-zero custody moves)", said_run)
        self.assertIn("(net-zero custody moves)", said_view)
        self.assertEqual(view.results["transactions"], run.results["transactions"])

    def test_a_registered_book_left_with_a_transfer_is_refused_by_neither(self):
        # The run refuses a taxable book only: a registered account's row
        # that nothing cancels is rewritten, by the run and by a view.
        def rows():
            return [_row("2025-01-02", 100, "BUYSELL", -4000.0),
                    _row("2025-10-01", -10, net=500.0)]
        named = dict(taxable=False, registered_book=True)
        run, said_run = self._walk(rows(), view=False, **named)
        view, said_view = self._walk(rows(), view=True, **named)
        self.assertEqual([(t.date, t.type) for t in run.books[0] if t.date == "2025-10-01"],
                         [("2025-10-01", "transfer_rewrite")])
        self.assertEqual([t.to_dict() for t in view.books[0]],
                         [t.to_dict() for t in run.books[0]])
        self.assertIn("rewrote 1 TRANSFER row(s)", said_run)
        self.assertIn("rewrote 1 TRANSFER row(s)", said_view)


# A taxable account that keeps its TRANSFER rows in the books (`transfers =
# true`), as `.tt` lines (made-up ticker and amounts, tax year 2024).
_KEEPS_TRANSFERS = "transfers = true\n"
# Two custody moves that each cancel out, a sale between them: the run nets
# both (50 days from the first transfer row to the last).
_TT_TWO_MOVES_AROUND_A_SALE = """\
BUYSELL 2024-01-10 09:30:00 QZA.TO 100 CAD 4.00 400.00 0
TRANSFER 2024-03-04 09:30:00 QZA.TO -100 CAD 4.50 450.00
TRANSFER 2024-03-06 09:30:00 QZA.TO 100 CAD 4.50 450.00
BUYSELL 2024-03-12 09:30:00 QZA.TO -20 CAD 4.50 90.00 0
TRANSFER 2024-04-03 09:30:00 QZA.TO -80 CAD 4.50 360.00
TRANSFER 2024-04-23 09:30:00 QZA.TO 80 CAD 0.0 0.0
BUYSELL 2024-09-16 09:30:00 QZA.TO -30 CAD 5.00 150.00 0
"""
# A custody move whose two rows bracket a purchase: the run refuses the book.
_TT_A_MOVE_AROUND_A_PURCHASE = """\
BUYSELL 2024-01-10 09:30:00 QZA.TO 100 CAD 4.00 400.00 0
TRANSFER 2024-03-04 09:30:00 QZA.TO -100 CAD 4.50 450.00
BUYSELL 2024-03-05 09:30:00 QZA.TO 10 CAD 4.50 45.00 0
TRANSFER 2024-03-06 09:30:00 QZA.TO 100 CAD 4.50 450.00
BUYSELL 2024-09-16 09:30:00 QZA.TO -30 CAD 5.00 150.00 0
"""


# Two taxable accounts (one ACB pool in Canada): `margin` trades; `second`
# holds a transfer in that nothing cancels, which the run refuses.
_SECOND_ACCOUNT = '\n[accounts.second]\ntype = "taxable"\n'
_TT_MARGIN_TRADES = """\
BUYSELL 2024-01-10 09:30:00 QZA.TO 100 CAD 4.00 400.00 0
BUYSELL 2024-09-16 09:30:00 QZA.TO -30 CAD 5.00 150.00 0
"""
_TT_SECOND_A_TRANSFER_IN = """\
BUYSELL 2024-02-01 09:30:00 QZA.TO 10 CAD 6.00 60.00 0
TRANSFER 2024-03-04 09:30:00 QZA.TO 50 CAD 8.00 400.00
"""


class TestTheViewsThroughTheCommands(unittest.TestCase):
    """`tjs audit` and `tjs wash-sales --explain` on made-up projects (backlog
    TJ-5690). The audit of a book the run nets ties: it listed a disposition
    on each transfer-out date, "MISSING from the check file(s)", and exited 1
    over books the run had just written. And the book the run refuses is
    refused by each view its own way, in a view's words: they showed a gain
    for it, at exit 0."""

    REFUSAL = ("taxable account margin: its input holds 2 TRANSFER row(s). TRANSFER is not "
               "allowed in taxable accounts")
    # A view's words: the book is called neither a taxable account's nor a
    # registered one's (a view given a book by hand cannot know), and the
    # flag named is the view's own, not taxjson-gains'.
    VIEW_REFUSAL = ("the book holds 2 TRANSFER row(s) (account margin). TRANSFER is not allowed "
                    "in a taxable account's book: `tjs run` stops on it — replace each with "
                    "the actual buy/sell history that established the position (standalone "
                    "`{tool}`, a registered account's book: pass --registered-book).")

    def _is_a_views_refusal(self, tool, said):
        self.assertIn(self.VIEW_REFUSAL.format(tool=tool), said)
        self.assertIn("2024-03-04", said)
        self.assertNotIn("taxable account margin:", said)
        self.assertNotIn("--taxable", said)

    def test_the_audit_of_a_book_the_run_nets_ties(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "netted", {"margin/margin.tt": _TT_TWO_MOVES_AROUND_A_SALE},
                           extra_accounts=_KEEPS_TRANSFERS)
            tj(root, "run", "--no-input")
            books = (root / "reports" / "margin.sum").read_text(encoding="utf-8")
            doc = tj(root, "audit", "--json", check=False)
            text = tj(root, "audit", "--summary", check=False)
        self.assertIn("auto-dropped 4 self-cancelling TRANSFER row(s)", books)
        self.assertEqual(doc.returncode, 0, doc.stderr[-1500:])
        audit = json.loads(doc.stdout)
        self.assertIs(audit["failed"], False)
        self.assertEqual([(e["date"], round(e["gain"], 2), e["tie_out"]["ties"])
                          for e in audit["events"]],
                         [("2024-03-12", 10.0, True), ("2024-09-16", 30.0, True)])
        self.assertEqual(round(audit["total_gain"], 2), 40.0)
        self.assertEqual(text.returncode, 0, text.stderr[-1500:])
        self.assertIn("2 tied, 0 MISMATCHED, 0 not found", text.stdout)
        self.assertNotIn("FAILED", text.stdout)
        # ...and the view's note is the run's, not a registered book's.
        self.assertIn("auto-dropped 4 self-cancelling TRANSFER row(s)", text.stderr)
        self.assertNotIn("rewrote", text.stderr)

    def test_each_view_refuses_the_book_the_run_refuses_its_own_way(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "refused", {"margin/margin.tt": _TT_A_MOVE_AROUND_A_PURCHASE},
                           extra_accounts=_KEEPS_TRANSFERS)
            run = tj(root, "run", "--no-input", check=False)
            doc = tj(root, "audit", "--json", check=False)
            plain = tj(root, "audit", check=False)
            details = tj(root, "audit", "--details", check=False)
            summary = tj(root, "audit", "--summary", check=False)
            explain = tj(root, "wash-sales", "--explain", check=False)
            # (the trace by hand, on the book the stopped run left)
            alone = tool_inproc(taxjson_explain.main, (
                "--wash-sales", "--country", "canada", "--year", "2024",
                "--option-premium-timing", "grant", "--option-grant-since", "2024",
                str(root / "work" / "margin_base.json")), prog="taxjson-explain")
        self.assertEqual(run.returncode, 1)
        self.assertIn(self.REFUSAL, run.stderr)
        self.assertIn("(standalone `taxjson-gains`: drop --taxable for a sheltered book)",
                      run.stderr)
        self.assertNotIn("--registered-book", run.stderr)
        # The audit: exit 1, the run's for the book (the views' one code,
        # VIEW_REFUSED: the owner's decision of 2026-12-09, TJ-5645; it was
        # the guard's 2), the refusal in a view's words, and the account not
        # audited, in every form; no disposition is shown.
        for form, r in (("--json", doc), ("plain", plain), ("--details", details),
                        ("--summary", summary)):
            with self.subTest(form):
                self.assertEqual(r.returncode, VIEW_REFUSED, r.stderr[-1500:])
                self._is_a_views_refusal("taxjson-audit", r.stderr)
                self.assertIn("not audited — margin: the audit stopped at the error above",
                              r.stderr)
                self.assertNotIn("rewrote", r.stderr)
                self.assertNotIn("auto-dropped", r.stderr)
        for r in (plain, details, summary):
            self.assertEqual(r.stdout, "")
        audit = json.loads(doc.stdout)
        self.assertIs(audit["failed"], True)
        self.assertEqual(audit["events"], [])
        self.assertEqual(audit["not_audited"], [{"account": "margin", "reason": "stopped"}])
        # The trace: the same exit, the refusal in a view's words, and no
        # trace.
        self.assertEqual(explain.returncode, VIEW_REFUSED, explain.stderr[-1500:])
        self._is_a_views_refusal("taxjson-explain", explain.stderr)
        self.assertNotIn("QZA.TO", explain.stdout)
        self.assertNotIn("rewrote", explain.stderr)
        # ...which is the tool's own exit for a refusal of the walk (1, as for
        # a transfer date it cannot place), not its guard's (2).
        code, out, err = alone
        self.assertEqual(code, 1, err[-1500:])
        self._is_a_views_refusal("taxjson-explain", " ".join(err.split()))
        self.assertNotIn("QZA.TO", out)


class TestTheViewsOfOneAccountOfAPool(unittest.TestCase):
    """`tjs audit --account NAME` and `tjs wash-sales NAME --explain` walk
    the pooled book of the taxable accounts whose books are in work/, as the
    full run does (backlog TJ-5690; docs/commands.md, `tjs audit`). A
    TRANSFER row the run refuses in another account of the pool stops them,
    also after a `tjs run --account NAME` that finished: the full run stopped
    on that account's book, which it had written to work/ first. Made-up
    rows (QZA.TO)."""

    def test_another_accounts_row_stops_the_views_of_one_account(self):
        with tempfile.TemporaryDirectory() as td:
            root = project(td, "pooled", {"margin/margin.tt": _TT_MARGIN_TRADES,
                                          "second/second.tt": _TT_SECOND_A_TRANSFER_IN},
                           extra_accounts=_SECOND_ACCOUNT)
            full = tj(root, "run", "--no-input", check=False)
            book = (root / "work" / "second_base.json").is_file()
            one = tj(root, "run", "--account", "margin", "--no-input", check=False)
            doc = tj(root, "audit", "--account", "margin", "--json", check=False)
            summary = tj(root, "audit", "--account", "margin", "--summary", check=False)
            explain = tj(root, "wash-sales", "margin", "--explain", check=False)
        # The full run stops on `second`, in the run's words, its book written.
        self.assertEqual(full.returncode, 1)
        self.assertIn("taxable account second: its input holds 1 TRANSFER row(s). TRANSFER is "
                      "not allowed in taxable accounts", full.stderr)
        self.assertTrue(book)
        # The run of `margin` alone finishes.
        self.assertEqual(one.returncode, 0, one.stderr[-1500:])
        # Its audit is stopped by the other account's row: exit 1 (TJ-5645),
        # the row's account named, both accounts of the pooled book not
        # audited.
        words = ("the book holds 1 TRANSFER row(s) (account second). TRANSFER is not allowed "
                 "in a taxable account's book: `tjs run` stops on it")
        for form, r in (("--json", doc), ("--summary", summary)):
            with self.subTest(form):
                self.assertEqual(r.returncode, VIEW_REFUSED, r.stderr[-1500:])
                self.assertIn(words, r.stderr)
                self.assertIn("account=second", r.stderr)
                self.assertIn("not audited — margin, second: the audit stopped at the error "
                              "above", r.stderr)
        self.assertEqual(summary.stdout, "")
        audit = json.loads(doc.stdout)
        self.assertIs(audit["failed"], True)
        self.assertEqual(audit["events"], [])
        self.assertEqual(audit["not_audited"], [{"account": "margin", "reason": "stopped"},
                                                {"account": "second", "reason": "stopped"}])
        # ...and so is its trace: exit 1, no denial traced.
        self.assertEqual(explain.returncode, 1, explain.stderr[-1500:])
        self.assertIn(words, explain.stderr)
        self.assertNotIn("QZA.TO —", explain.stdout)


class TestABookGivenByHand(unittest.TestCase):
    """taxjson-audit and taxjson-explain run by hand on a registered account's
    book left with a TRANSFER row (backlog TJ-5690). A view reads a book as a
    taxable account's unless --registered-book says otherwise, so it refuses
    this one as the run refuses a taxable account's. The refusal said "taxable
    account rrsp" and named taxjson-gains' flag ("drop --taxable"), which
    neither tool has: it calls the book neither kind, since the tool cannot
    know which it was given, and names --registered-book. With the flag the
    book is walked as the run walks it. A made-up book (QZA.TO)."""

    # Each refuses with the views' one code (VIEW_REFUSED, the run's 1:
    # TJ-5645; taxjson-audit's was its guard's 2).
    TOOLS = (("taxjson-explain", taxjson_explain.main, 1, lambda book: ("--list", book)),
             ("taxjson-audit", taxjson_audit.main, 1, lambda book: ("--base", book, "--summary")))

    def _run(self, *flags):
        """{tool: (exit code, stdout, stderr on one line)} on the book."""
        rows = [_row("2025-01-02", 100, "BUYSELL", -4000.0, account="rrsp"),
                _row("2025-06-10", 30, net=-1350.0, account="rrsp"),
                _row("2025-09-16", -50, "BUYSELL", 2500.0, account="rrsp")]
        with tempfile.TemporaryDirectory() as td:
            book = Path(td) / "rrsp_base.json"
            book.write_text(json.dumps({"transactions": [t.to_dict() for t in rows]}),
                            encoding="utf-8")
            said = {}
            for tool, main, _code, argv in self.TOOLS:
                code, out, err = tool_inproc(
                    main, ("--country", "canada", *flags, *argv(str(book))), prog=tool)
                said[tool] = (code, out, " ".join(err.split()))
        return said

    def test_the_refusal_names_the_registered_book_flag_and_calls_the_book_neither_kind(self):
        said = self._run()
        for tool, _main, refused, _argv in self.TOOLS:
            with self.subTest(tool):
                code, out, err = said[tool]
                self.assertEqual(code, refused, err[-1500:])
                self.assertIn(
                    "the book holds 1 TRANSFER row(s) (account rrsp). TRANSFER is not allowed "
                    "in a taxable account's book: `tjs run` stops on it — replace each with "
                    "the actual buy/sell history that established the position (standalone "
                    f"`{tool}`, a registered account's book: pass --registered-book). "
                    "2025-06-10 QZA.TO qty= 30.0 account=rrsp", err)
                self.assertNotIn("taxable account rrsp", err)
                self.assertNotIn("--taxable", err)
                self.assertNotIn("taxjson-gains`", err)
                self.assertNotIn("QZA.TO", out)

    def test_with_the_flag_the_book_is_walked_as_a_registered_accounts(self):
        said = self._run("--registered-book")
        for tool, _main, _refused, _argv in self.TOOLS:
            with self.subTest(tool):
                code, out, err = said[tool]
                self.assertEqual(code, 0, err[-1500:])
                self.assertIn("rewrote 1 TRANSFER row(s)", err)
                self.assertNotIn("the book holds", err)
        # (the trace lists the account's sale; the audit's summary counts it)
        self.assertIn("QZA.TO", said["taxjson-explain"][1])


class TestWhatACallerNamesReachesItsCommand(unittest.TestCase):
    """Three callers whose flags a wrong word at the call would move with no
    other test's notice (`CALLERS` pins the call as written; here, what the
    command is handed): the full-history build's filed years, the trace's
    ALLOWLOSS positions, check-filed's recorded option timing."""

    def test_the_full_history_build_is_handed_the_filed_years(self):
        from taxjson.cli import common
        from taxjson.project.settings import as_settings
        (_WORK / "margin_base.json").write_text(json.dumps({"transactions": []}), encoding="utf-8")
        self.addCleanup((_WORK / "margin_base.json").unlink)
        seen = {}

        def execute(_table, ctx, *rows, **_kw):
            seen["cmd"] = list(ctx.own)
        with mock.patch.object(common.ST, "execute", execute), \
                mock.patch.object(common, "_built_now", lambda *_a: None), \
                mock.patch.object(common, "_built_this_command", lambda _p: False), \
                mock.patch.object(common, "_warn_unconverged_views", lambda *_a: None), \
                mock.patch.object(common, "record_full_history_checks", lambda *_a: None), \
                mock.patch.object(common, "_registered_book", lambda *_a, **_k: None), \
                mock.patch.object(common, "load_config", lambda *_a, **_k: {
                    "accounts": {"margin": {"type": "taxable"}}}), \
                mock.patch.object(common, "_missing_history_arg", lambda _r: _TMP):
            out = common._gains_all_file(_TMP, _WORK, "margin", as_settings(_US))
        self.assertEqual(out.name, "margin_gains_all.json")
        cmd = seen["cmd"]
        at = cmd.index("--locked-year")
        self.assertEqual(cmd[at:at + 4], ["--locked-year", "2023", "--locked-record",
                                          _LOCK_RECORDS[0]])
        # ...and the whole of the account's flags, as its gains stage has them.
        want = engine_flags(_US, Book(True, False), root=_TMP, cache=_WORK, mh=_TMP)
        self.assertEqual([a for a in cmd if a in want], want)
        self.assertNotIn("--year", cmd)

    def test_the_trace_is_handed_the_allowloss_positions(self):
        from types import SimpleNamespace
        from taxjson.cli import explain
        (_TMP / "taxjson.toml").write_text(
            '[settings]\ncountry = "canada"\nyear = 2025\nbase_currency = "CAD"\n\n'
            '[accounts.margin]\ntype = "taxable"\n', encoding="utf-8")
        (_WORK / "margin_base.json").write_text(json.dumps({"transactions": []}), encoding="utf-8")
        self.addCleanup((_TMP / "taxjson.toml").unlink)
        self.addCleanup((_WORK / "margin_base.json").unlink)
        seen = []

        def child(cmd, **_kw):
            seen.append(list(cmd))
            return SimpleNamespace(stdout="", stderr="", returncode=3)     # (no denial)
        with mock.patch("taxjson.pipeline.dispatch.run_cmd", child), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            explain._explain_wash_sales(_TMP, _WORK, ("margin",))
        cmd, = seen
        at = cmd.index("--loss-overrides")
        self.assertEqual(cmd[at + 1], str(_WORK / "loss_overrides.json"))
        # (a trace has no flag for the filed years)
        self.assertNotIn("--locked-year", cmd)

    def test_check_filed_recomputes_with_the_timing_the_lock_recorded(self):
        from taxjson.bin.taxjson_filed import recompute_year
        (_WORK / "margin_base.json").write_text(json.dumps({"transactions": []}), encoding="utf-8")
        self.addCleanup((_WORK / "margin_base.json").unlink)
        seen = {}

        def fake_run(cmd, out):
            seen["cmd"] = list(cmd)
            Path(out).write_text(json.dumps({"transactions": [], "summary": {}}), encoding="utf-8")
        # The project now: grant timing since 2024, buy-backs superficial.
        # The lock of 2023: grant timing since 2022.
        recorded = {"option_premium_timing": "grant", "option_grant_since": 2022}
        recompute_year(_WORK, "margin", 2023, dict(_CA), "", fake_run, option_timing=recorded)
        cmd = seen["cmd"]
        at = cmd.index("--option-grant-since")
        self.assertEqual(cmd[at + 1], "2022")
        self.assertEqual(cmd.count("--option-grant-since"), 1)
        # ...and with none recorded, the project's.
        recompute_year(_WORK, "margin", 2023, dict(_CA), "", fake_run)
        cmd = seen["cmd"]
        self.assertEqual(cmd[cmd.index("--option-grant-since") + 1], "2024")
        # Either way the rest of the run's flags: the income dating, the positions.
        self.assertIn("--corporate-distribution", cmd)
        self.assertIn("--loss-overrides", cmd)


class TestEngineRequest(unittest.TestCase):
    """lib/pipeline `engine_request`: a named override is a GainsRequest field."""

    def test_an_unknown_name_is_refused(self):
        with self.assertRaises(TypeError) as c:
            PL.engine_request(None, country="canada", taxible=True)
        self.assertIn("taxible", str(c.exception))

    def test_a_flag_not_defined_reads_as_not_given(self):
        import argparse
        req = PL.engine_request(argparse.Namespace(country="usa"))
        self.assertEqual(_walk(req), _walk(PL.GainsRequest(country="usa")))

    def test_every_flag_of_the_runs_parser_reaches_its_field(self):
        # Each name in the table is a flag taxjson-gains defines, and a field.
        import dataclasses
        args = _parsed(taxjson_gains._parse_args, ["--country", "canada", "book.json"])
        fields = {f.name for f in dataclasses.fields(PL.GainsRequest)}
        for field, dest in PL._REQUEST_FLAGS:
            self.assertTrue(hasattr(args, dest), dest)
            self.assertIn(field, fields)


if __name__ == "__main__":
    unittest.main()
