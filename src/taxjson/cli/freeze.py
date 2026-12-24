"""close-year's freeze: the inputs a lock reads copied into the year and
taxjson.toml rewritten to read them (`_freeze_inputs`, `_frozen_with_books`), a
freeze taken before its year ended thawed again (`_thaw_partial_freeze`), and the
reports as filed kept beside the lock (`_keep_filed_reports`)."""
import contextlib
import hashlib
import re
import secrets
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from taxjson.project.settings import Settings
from taxjson.lib import holdings_freeze as _HF
from taxjson.lib import project_layout as _PL
from taxjson.lib.safe_write import write_atomic as _write_atomic
from taxjson.lib.write_step import WriteStep

from taxjson.cli.common import _FROZEN_NOTE_PREFIX
from taxjson.pipeline.config import _config_shown, _read_config_text
from taxjson.pipeline.messages import _PROG, _die, _die_input, _say


def _config_rewrite_target(root: Path, nothing: str, then: str = "close") -> Path:
    """The file close-year writes to rewrite taxjson.toml (its freeze
    and thaw; unclose-year's too, `then` "reopen"), checked before
    anything is written, as every editor of a
    user file checks it (lib/safe_write.write_user_file; backlog
    TJ-0918): a link inside the project is followed (the link stays,
    its target is written), a link leaving it is refused, and so is a
    read-only file (made read-only to keep it as it is)."""
    from taxjson.lib.cli_diag import cannot_write
    from taxjson.lib.safe_write import (ReadOnlyFileError, link_outside,
                                        refuse_read_only)
    cfg_path = root / _PL.CONFIG
    tgt = link_outside(cfg_path, root)
    if tgt is not None:
        _die_input(f"{_config_shown(cfg_path)} is a symlink to {tgt}, "
                   f"outside the project — never written through: "
                   f"replace the link with a copy, then {then}", nothing)
    real = cfg_path.resolve() if cfg_path.is_symlink() else cfg_path
    try:
        refuse_read_only(real)
    except ReadOnlyFileError as e:
        _h, _fix = cannot_write(_config_shown(cfg_path), e, cfg_path)
        _die_input(_h, *([_fix] if _fix else []), nothing)
    return real


_FROZEN_NOTE = ("## frozen by `tjs close-year`: this year reads its "
                "own copy of the exports it was filed from")
# The note above the second key the freeze comments out (the first
# carries _FROZEN_NOTE; the keys need not be adjacent).
_FROZEN_NOTE_2 = "## frozen by `tjs close-year` too"


def _one_frozen_note(text: str) -> str:
    """The second note dropped when its key directly follows the first
    key: one note reads over both (workflow audit 2026-10)."""
    lines = text.split("\n")
    for i, ln in enumerate(lines[:-2]):
        if ln == _FROZEN_NOTE and lines[i + 2] == _FROZEN_NOTE_2 \
                and lines[i + 1].startswith("# "):
            del lines[i + 2]
            break
    return "\n".join(lines)


def _gitignore_hides_filed_reports(root: Path) -> Optional[str]:
    """The `.gitignore` line (an unanchored `reports/`, the scaffold
    before this release) that also ignores filed/<year>/reports/, else
    None: the reports as filed would never be committed. The project's
    own file, else the one in the folder holding the year folders."""
    for d in (root, root.parent):
        try:
            lines = (d / ".gitignore").read_text(
                encoding="utf-8").splitlines()
        except OSError:
            continue
        for ln in lines:
            if ln.strip() in ("reports/", "reports", "**/reports/"):
                return ln.strip()
        return None
    return None


def _user_layout_copies(root: Path, cfg) -> List[Tuple[Path, Path]]:
    """A generic-importer layout outside the project (the user's folder,
    or one taxjson ships) that the books are read with
    (checklist.input_files lists it): copied
    into the project's layouts/, which shadows the user's, so the frozen
    year reads its own copy (TJ-2146)."""
    from taxjson.lib.brokerages.generic import layout_dirs_of
    from taxjson.lib.checklist import input_files
    users = [Path(d).resolve() for d in layout_dirs_of(root)[1:]]
    return [(p, root / "layouts" / p.name) for p in input_files(root, cfg)
            if p.suffix.lower() == ".toml" and p.parent.resolve() in users]


def _refuse(input_error: bool, msg: str, *details: str) -> None:
    """A refusal of lib code (lib/holdings_freeze) as the command's error:
    exit 2 for an input, else 1."""
    (_die_input if input_error else _die)(msg, *details)


def _frozen_config_text(root: Path, shared: bool, shared_tob: bool,
                        shared_hold: bool) -> Tuple[str, List[str]]:
    """The freeze's taxjson.toml: (its text with the settings of the
    shared folders it copied commented out under close-year's notes,
    the problems the result's [settings] has — [] when none)."""
    text = _read_config_text(root / _PL.CONFIG)
    try:
        if shared:
            text = _PL.set_key_text(
                text, ("settings", _PL.INPUTS_KEY), None,
                note=_FROZEN_NOTE)
        if shared_hold:
            text = _PL.set_key_text(
                text, ("settings", _PL.HOLDINGS_KEY), None,
                note=_HF.FROZEN_NOTE)
        if shared_tob:
            text = _PL.set_key_text(
                text, ("settings", _PL.TOBASE_KEY), None,
                note=_FROZEN_NOTE_2 if shared else _FROZEN_NOTE)
        if shared and shared_tob:
            text = _one_frozen_note(text)
        return text, _PL.setting_problems(
            root, _PL.parse_config_text(text).get("settings") or {})
    except _PL.LayoutError as e:
        return text, [str(e)]


def _frozen_with_books(root: Path, cfg: Dict[str, Any], settings: Settings, year: int,
                       **freeze: Any) -> Dict[str, Any]:
    """The lock's `frozen` record: the freeze of the inputs
    (`_freeze_inputs`, which takes `freeze`) and the hashes of the books
    the lock is closed from (`books`, lib/checklist `book_hashes`): a lock
    put in place after a run is no change only when they are the books'
    then (`_locks_from_these_books`, TJ-4311)."""
    from taxjson.lib.checklist import book_hashes
    return dict(_freeze_inputs(root, cfg, settings, year, **freeze),
                books=book_hashes(root, cfg))


def _freeze_inputs(root: Path, cfg: Dict[str, Any],
                   settings: Settings, year: int, *,
                   nothing: str,
                   previous: Optional[Dict[str, Any]] = None,
                   partial: bool = False,
                   undo: Optional[List[Callable[[], None]]] = None
                   ) -> Dict[str, Any]:
    """close-year's freeze. With exports shared by every year
    (`inputs_dir`), every file the run read (lib/checklist.input_files)
    is copied into this project's own inputs/<account>/, the shared
    tobase.map beside ticker.map, a shared holdings folder's snapshots of
    the year into holdings/ (lib/holdings_freeze), and taxjson.toml stops
    naming the shared ones (commented out under _FROZEN_NOTE; lib/project_layout:
    a project with no `inputs_dir` reads its own inputs/). A project
    that already reads its own files only records them. Returns the
    lock's `frozen` record: the settings replaced (None when none),
    how many files were copied, and the hashes of every input
    (lib/checklist.input_fingerprint) the frozen books come from.
    Refuses (nothing written) when inputs/<account>/ already holds
    files this project does not read, or taxjson.toml cannot be
    edited safely. `partial` (a year that has not ended, locked with
    --force): nothing is copied and taxjson.toml is left alone — the
    year goes on reading the shared exports, so its later trades show
    as drift against the hashes — and the record says `partial`
    (workflow audit 2026-10-23). `undo`: given a list, the freeze
    appends, before its first write, the step that takes it back (the
    copies removed, taxjson.toml as it was), run when the lock is not
    written (backlog TJ-0917, TJ-4627)."""
    from taxjson.lib.checklist import (frozen_files, input_files,
                                       input_fingerprint)
    if partial:
        return {"partial": True, "inputs_dir": None, "tobase_map": None,
                "copied": 0,
                "inputs": frozen_files(input_fingerprint(root, cfg))}
    shared = _PL.shared_inputs(root)
    shared_tob = _PL.shared_tobase(root)
    shared_hold = _PL.shared_holdings(root)
    # taxjson.toml is checked before the first copy (backlog TJ-0918).
    cfg_real = (_config_rewrite_target(root, nothing)
                if shared or shared_tob or shared_hold else None)
    # A year frozen before (re-closed with --force) keeps the record
    # of the shared folders it stopped naming: new-year reads it.
    previous = previous if isinstance(previous, dict) else {}
    rec: Dict[str, Any] = {
        "inputs_dir": previous.get("inputs_dir") if not shared else None,
        "tobase_map": previous.get("tobase_map") if not shared_tob
        else None,
        "copied": 0}
    copies: List[Tuple[Path, Path]] = []
    if shared:
        src_dir = _PL.inputs_dir(root)
        own = root / _PL.INPUTS
        busy = []
        for a in sorted(cfg.get("accounts") or {}):
            try:
                if any(p.is_file() for p in (own / a).iterdir()):
                    busy.append(a)
            except OSError:
                continue
        if busy:
            _die(f"inputs/{busy[0]}/ already holds files this project "
                 f"does not read"
                 + (f" (and {len(busy) - 1} more account folder(s))"
                    if len(busy) > 1 else ""),
                 f"close-year copies each account's exports from "
                 f"{_PL.shown(src_dir, root)}/ into this project's "
                 f"inputs/ — move those files away (into the shared "
                 f"folder if they belong to the books), then close. "
                 f"{nothing}")
        from taxjson.lib import crypto_sends as _CS

        def _generated(p: Path) -> bool:
            try:
                return (p.name.lower() == _CS.TT_NAME and (
                    _CS.read_tt(p) or "").startswith(_CS.GENERATED_MARK))
            except ValueError:
                return False

        for p in input_files(root, cfg):
            try:
                rel = p.relative_to(src_dir)
            except ValueError:
                continue            # the project's own files
            if _generated(p):
                # An older taxjson's crypto_sends.tt in the shared
                # folder: the books never read it (_account_tt_files),
                # the frozen year would.
                continue
            copies.append((p, own / rel))
        rec["inputs_dir"] = settings.inputs_dir
    copies += _user_layout_copies(root, cfg)
    rec["copied"] = len(copies)             # the exports; tobase.map apart
    copies += _HF.freeze(root, cfg, settings.holdings_dir, shared_hold,
                         previous, rec, nothing, _refuse)
    if shared:
        # The crypto_sends.tt this year generated in work/ goes where the
        # frozen year reads and writes it, inputs/<account>/, so the lock
        # records it there: else the next run's copy was "a frozen input
        # changed — restore it" for good (backlog TJ-0089).
        for a in sorted(cfg.get("accounts") or {}):
            gen = _CS.tt_path(root, a)
            if gen.is_file():
                copies.append((gen, root / _PL.INPUTS / a / _CS.TT_NAME))
    if shared_tob:
        copies.append((_PL.tobase_map_path(root), root / _PL.TOBASE_MAP))
        rec["tobase_map"] = settings.tobase_map
    done: List[Path] = []
    made_dirs: List[Path] = []
    cfg_before: Optional[bytes] = None

    def _undo() -> None:
        # taxjson.toml as it was, when the freeze rewrote it (a second
        # call finds it as it was).
        if cfg_before is not None and cfg_real is not None:
            try:
                if cfg_real.read_bytes() != cfg_before:
                    _write_atomic(cfg_real, cfg_before, keep_mode=True)
            except OSError as e:
                _say("warning", f"taxjson.toml could not be put back "
                     f"as it was before close-year: {e.strerror or e}",
                     "It no longer names the shared folders: set "
                     "inputs_dir (tobase_map, holdings_dir) again by hand.",
                     prog=f"{_PROG} close-year")
        for d in done:
            with contextlib.suppress(OSError):
                d.unlink()
        # The folders the copies made, deepest first, when empty.
        for d in reversed(made_dirs):
            with contextlib.suppress(OSError):
                d.rmdir()

    if undo is not None:
        undo.append(_undo)          # before the first write (TJ-4627)
    src = dst = None
    try:
        for src, dst in copies:
            for _d in reversed([dst.parent, *dst.parent.parents]):
                if root in _d.parents and not _d.exists() \
                        and _d not in made_dirs:
                    made_dirs.append(_d)
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Recorded first: a halfway copy goes, a file there before stays.
            if not (dst.exists() or dst.is_symlink()):
                done.append(dst)
            shutil.copy2(src, dst)
    except OSError as e:
        _undo()
        _die_input(f"cannot copy {_PL.shown(src, root)} to "
                   f"{_PL.shown(dst, root)}: {e.strerror or e}", nothing)
    if shared or shared_tob or shared_hold:
        text, bad = _frozen_config_text(root, shared, shared_tob,
                                        shared_hold)
        if bad:
            _undo()
            _die(f"taxjson.toml cannot be pointed at the frozen copy: "
                 f"{bad[0]}", nothing)
        try:
            cfg_before = cfg_real.read_bytes()
            # A link inside the project stays a link: its target is
            # written, with its permission bits (backlog TJ-0918).
            _write_atomic(cfg_real, text, keep_mode=True)
        except OSError as e:
            _undo()
            _die_input(f"cannot rewrite taxjson.toml: {e.strerror or e}",
                       nothing)
    rec["inputs"] = frozen_files(input_fingerprint(root, cfg))
    return rec


def _thaw_text(text: str, keys: Sequence[str]) -> str:
    """taxjson.toml's text with the `keys` (inputs_dir / tobase_map)
    close-year's freeze commented out under its note set again: the
    note dropped, the commented line restored as it was."""
    lines = text.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith(_FROZEN_NOTE_PREFIX):
            j = i + 1
            thawed: List[str] = []
            while j < len(lines):
                m = re.match(r"#\s*(inputs_dir|tobase_map)(\s*=.*)$",
                             lines[j].strip())
                if not m or m.group(1) not in keys:
                    break
                thawed.append(m.group(1) + m.group(2))
                j += 1
            if thawed:
                out += thawed
                i = j
                continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def _thaw_partial_freeze(root: Path, cfg: Dict[str, Any], year: int,
                         old_lock: Any, *, nothing: str) -> None:
    """A lock taken before its year ended by a taxjson that froze it
    anyway (v0.31.0 / v0.31.1): the year reads a copy of the exports as
    they were then, so the rest of the year never reached its books and
    re-closing locked the partial figures (workflow audit 2026-10-23,
    item 7). close-year --force first thaws it — taxjson.toml names the
    shared folders the lock recorded again, the unchanged copies are
    removed, the lock's `frozen` record becomes a `partial` one (hashed
    only) — then stops, so the books are rebuilt from the shared
    exports before the year is closed. Returns when there is nothing to
    thaw; refuses, changing nothing, when a copy was edited or added
    since, or is not in the shared folder."""
    import json as _json
    from taxjson.bin import taxjson_filed
    from taxjson.lib import filed_locks
    fz = old_lock.get("frozen") if isinstance(old_lock, dict) else None
    if (not isinstance(fz, dict) or fz.get("partial")
            or not filed_locks.partial_year_note(old_lock, year)):
        return
    want: Dict[str, str] = {}
    for key, rk, shared in (
            (_PL.INPUTS_KEY, "inputs_dir", _PL.shared_inputs(root)),
            (_PL.TOBASE_KEY, "tobase_map", _PL.shared_tobase(root))):
        v = fz.get(rk)
        if isinstance(v, str) and v.strip() and not shared:
            want[key] = v
    if not want:
        return
    hashes = fz.get("inputs") if isinstance(fz.get("inputs"), dict) else {}

    def _shared_path(v: str) -> Path:
        q = Path(v).expanduser()
        return q if q.is_absolute() else root / q

    removes: List[Path] = []
    bad: List[str] = []
    if _PL.INPUTS_KEY in want:
        src_dir = _shared_path(want[_PL.INPUTS_KEY])
        own = root / _PL.INPUTS
        for a in sorted(cfg.get("accounts") or {}):
            try:
                files = sorted(p for p in (own / a).iterdir()
                               if p.is_file())
            except OSError:
                continue
            for p in files:
                key = f"{_PL.INPUTS}/{a}/{p.name}"
                try:
                    digest = hashlib.sha256(p.read_bytes()).hexdigest()
                except OSError as e:
                    bad.append(f"{key}: {e.strerror or e}")
                    continue
                if hashes.get(key) != digest:
                    bad.append(f"{key} ("
                               + ("changed since the freeze"
                                  if key in hashes
                                  else "added after the freeze") + ")")
                elif not (src_dir / a / p.name).is_file():
                    bad.append(f"{key} (not in "
                               f"{want[_PL.INPUTS_KEY]}/{a}/)")
                else:
                    removes.append(p)
    if _PL.TOBASE_KEY in want:
        own_tob = root / _PL.TOBASE_MAP
        if own_tob.is_file():
            try:
                digest = hashlib.sha256(own_tob.read_bytes()).hexdigest()
            except OSError as e:
                digest = ""
                bad.append(f"{_PL.TOBASE_MAP}: {e.strerror or e}")
            if digest and digest not in {v for k, v in hashes.items()
                                         if k.endswith(_PL.TOBASE_MAP)}:
                bad.append(f"{_PL.TOBASE_MAP} (changed since the freeze)")
            elif digest and not _shared_path(
                    want[_PL.TOBASE_KEY]).is_file():
                bad.append(f"{_PL.TOBASE_MAP} (no "
                           f"{want[_PL.TOBASE_KEY]})")
            elif digest:
                removes.append(own_tob)
    _at = str(old_lock.get("closed_at") or "")[:10]
    _what = (f"the {year} lock being replaced was taken on {_at}, before "
             f"the year ended, and froze a copy of the exports as they "
             f"were then: the books never got the rest of the year")
    if bad:
        _die(_what, *[f"- {b}" for b in bad[:6]],
             f"Move each into the shared folder (if it belongs to the "
             f"books) or out of the project; close-year then reads the "
             f"shared exports again. {nothing}")
    cfg_path = root / _PL.CONFIG
    text = _thaw_text(_read_config_text(cfg_path), list(want))
    try:
        for key, v in want.items():
            st = _PL.parse_config_text(text).get("settings") or {}
            if st.get(key) != v:
                text = _PL.set_key_text(text, ("settings", key), v,
                                        after=_PL.EXPORTS_KEY)
        _st = _PL.parse_config_text(text).get("settings") or {}
        # The frozen tobase.map beside the setting goes with the thaw.
        _both = (_PL.tobase_both_problem(root, _st)
                 if root / _PL.TOBASE_MAP in removes else None)
        bad_set = [b for b in _PL.setting_problems(root, _st)
                   if b != _both]
    except _PL.LayoutError as e:
        bad_set = [str(e)]
    if bad_set:
        _die(_what, f"taxjson.toml cannot name the shared folders again: "
             f"{bad_set[0]}", nothing)
    # Written through a link inside the project; a read-only one is
    # refused before anything changes (backlog TJ-0918).
    cfg_real = _config_rewrite_target(root, nothing)
    lock_path = taxjson_filed.snapshot_path(root, year)
    doc = dict(old_lock)
    doc["frozen"] = {"partial": True, "inputs_dir": None,
                     "tobase_map": None, "copied": 0, "inputs": hashes}
    try:
        _write_atomic(cfg_real, text, keep_mode=True)
        _write_atomic(lock_path, _json.dumps(doc, indent=2, sort_keys=True)
                      + "\n")
        for p in removes:
            p.unlink()
        for a in sorted(cfg.get("accounts") or {}):
            with contextlib.suppress(OSError):
                (root / _PL.INPUTS / a).rmdir()
        with contextlib.suppress(OSError):
            (root / _PL.INPUTS).rmdir()
    except OSError as e:
        _die_input(_what, f"the thaw did not finish: {e.strerror or e}",
                   f"Check that taxjson.toml names "
                   f"{' and '.join(want.values())} and remove the copies "
                   f"in {_PL.INPUTS}/ by hand, then `tjs run` and close.")
    _die(_what,
         f"Thawed: taxjson.toml reads {' and '.join(want.values())} "
         f"again, the {len(removes)} unchanged copied file(s) are "
         f"removed, and the {year} lock is a partial snapshot (its "
         f"inputs hashed, not frozen).",
         f"Run `tjs run` (later trades in {year} now show as drift), "
         f"then close the year after filing. Nothing was locked.")


def _keep_filed_reports(root: Path, year: int, *, nothing: str,
                        state: WriteStep) -> int:
    """The reports as filed, what `tjs compare filed` diffs against, put
    in place before the lock is written (close-year's commit point):
    reports/ copied into a new folder of this call's own in
    filed/<year>/, which then takes the name filed/<year>/reports/; one
    there already (--force) is moved into a holding folder of its own
    first. Each write's undo step (`state`) is added before the write:
    the new folder removed, the old one returned, the folders made
    removed; the holding folder goes once the lock is written. Returns
    the number of files kept. A report that cannot be read, or a folder
    that cannot be written, is a refusal (exit 2) with nothing written:
    it was a warning after the lock, the year closed without them
    (backlog TJ-4627)."""
    from taxjson.lib import compare as _cmp
    dest = _cmp.filed_reports_dir(root, year)
    # This call's own folders: named, and their undo steps added, before
    # they are made.
    _tag = secrets.token_hex(8)
    stage = dest.parent / f".reports.{_tag}.part"
    hold = dest.parent / f".reports.{_tag}.old"
    undo = state.undo

    def _new_out() -> None:
        if not stage.exists():          # renamed: the new reports
            shutil.rmtree(dest)

    def _old_back() -> None:
        old = hold / dest.name
        if old.exists() or old.is_symlink():
            try:
                old.rename(dest)
            except OSError as e:
                _say("warning", f"the reports as filed before this close "
                     f"could not be put back: {e.strerror or e}",
                     f"They are in {_PL.shown(old, root)}/: move them to "
                     f"{_PL.shown(dest, root)}/.", prog=f"{_PROG} close-year")
                raise

    try:
        files = _cmp.report_files(root / "reports")
        for d in (dest.parent.parent, dest.parent):     # filed/, filed/<year>/
            if not d.is_dir():
                undo.append(d.rmdir)
                d.mkdir()
        undo.append(lambda: shutil.rmtree(stage))
        stage.mkdir(mode=0o700)
        for name, data in files.items():
            _write_atomic(stage / name, data)
        if dest.exists() or dest.is_symlink():
            undo += [hold.rmdir, _old_back]     # hold/ empty once put back
            state.done.append(lambda: shutil.rmtree(hold))
            hold.mkdir(mode=0o700)
            dest.rename(hold / dest.name)
        undo.append(_new_out)
        stage.rename(dest)
    except (OSError, _cmp.CompareError) as e:
        why = (str(e) if isinstance(e, _cmp.CompareError) else
               f"{_PL.shown(dest, root)}/: {e.strerror or e}")
        _die_input(f"the reports as filed cannot be kept: {why}",
                   f"The lock is written only after them (`tjs compare "
                   f"filed` diffs against them): fix that, then close "
                   f"again. {nothing}")
    return len(files)


def _frozen_summary(rec: Dict[str, Any], kept: int, year: int,
                    details: bool) -> str:
    """close-year's `Frozen:` line: what was copied and where the
    reports as filed are; --details adds what reads them."""
    if rec.get("partial"):
        what = (f"nothing — {year} has not ended: it keeps reading its "
                f"exports, so later trades show as drift; the close "
                f"after filing freezes them")
        if kept:
            what += f"; reports so far: filed/{year}/reports/"
        if details:
            what += (f"; {len(rec.get('inputs') or {})} input file(s) "
                     f"hashed in the lock — `tjs check-filed` names "
                     f"each one that changes")
        return what
    if rec.get("copied"):
        what = (f"inputs/ ({rec['copied']} file(s) copied from "
                f"{rec.get('inputs_dir') or 'the shared folder'}"
                + (f", tobase.map from {rec['tobase_map']}"
                   if rec.get("tobase_map") else "") + ")")
    elif rec.get("tobase_map") and not rec.get("inputs_dir"):
        what = (f"the project's own inputs/; tobase.map copied from "
                f"{rec['tobase_map']}")
    else:
        what = "the project's own inputs/" + (
            f" (frozen earlier from {rec['inputs_dir']})"
            if rec.get("inputs_dir") else "")
    what += _HF.summary(rec, year)          # (the snapshots: TJ-5367)
    if kept:
        what += f"; reports as filed: filed/{year}/reports/"
    if details:
        what += (f"; {len(rec.get('inputs') or {})} input file(s) hashed "
                 f"in the lock — taxjson.toml reads the copy from now on, "
                 f"`tjs check-filed` says when a frozen input "
                 f"changes, `tjs compare filed` diffs the reports")
    return what
