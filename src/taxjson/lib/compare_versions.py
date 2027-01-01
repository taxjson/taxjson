"""`tjs compare-versions A B`: two installed releases, each run on a
copy of the project, and the files of their runs that differ.

What it does, in order (`compare`):

- The temporary folder must be outside what is copied
  (`refuse_temp_inside`), and what an earlier, killed compare-versions
  left there is removed and named (`sweep_leftovers`: only a folder
  carrying this command's marker whose owner process is gone).
- A and B are named as TAXJSON_VERSION names them (`side`): an installed
  side-by-side copy `vX.Y.Z` (lib/versions `resolve`: installed, and its
  checkout still at its tag), `dev` (the development checkout) or
  `default` (the copy `tjs default` names; where none is set, the old
  layout, the `tjs` on PATH outside any `tjs use`). Refused before
  anything is copied: a version that is not installed, a copy that is
  no longer its release, the same install twice, a launcher whose
  `tjs --version` is not the version its copy is marked as.
- The project is copied to a private temporary folder (mode 0700),
  laid out as `tjs snapshot` lays a project out (lib/compare
  `full_sources`: a year folder beside the shared folders it reads),
  without what a run generates: reports/, the folder `exports_dir`
  names, the command logs, the snapshots, and work/ but for what
  `tjs clean` keeps there because no run can make it again (lib/clean
  `kept_why`: the fetched prices, the generated crypto_sends.tt, an
  older layout's elections). The project itself is never written. A
  link that does not stay in the copy, or a setting that names a folder
  outside it, is refused: a run in the copy would read, and could
  write, the real folder.
- Each version runs a full `tjs run` in the copy, one after the other,
  at the SAME path (so a path is never a difference), through its own
  launcher by its path, with an environment made here (`child_env`):
  TAXJSON_OFFLINE=1, TAXJSON_WIDTH=0, and a private HOME holding a copy
  of the two rate caches and of the user's generic-importer layouts
  (`private_home`): an old release cannot rewrite the real caches, and
  both runs start from the same cache bytes. Between the runs the copy
  is made again from the pristine one (a run may write its inputs: an
  election, requires_taxjson). The run stops when this command is
  stopped, and when it is killed (`_die_with_parent`, `_watch`).
- A run that fails, or that writes no report, stops the command, exit
  2: its `Error:` lines are shown and nothing is presented as a
  comparison. A run that ends with exit 0 after printing `Error:` lines
  is compared, and the result says so.
- Compared (`diff_runs`): EVERYTHING a run wrote under reports/, work/
  and the exports folder, but for the named non-results of work/
  (`NOT_RESULTS`: records, fingerprints, stamps, messages, caches,
  locks) and hidden files of the other two. A file whose bytes are the
  same is identical. Else a JSON document (whatever its suffix) is
  compared by its values, numbers exactly, as decimals: no tolerance;
  the top-level keys that only date it or name the build aside
  (`VOLATILE_KEYS`). Any other text by its lines, without the ones that
  only date it (lib/compare `normalized`). Anything else by its bytes.
  Every result says how many files of each area were compared and what
  was left out.

Not compared, and said in every result: what a command computes when it
runs (`tjs sum`, `tjs gains-cra`, `tjs t1135`, `tjs estimate`,
`tjs form-export`): only what `tjs run` writes is.

The temporary folder holds real data: it is removed when the command
ends, however it ends (an error, Ctrl-C, SIGTERM); `--keep` leaves it
and says where it is. Exit 0: no difference; 1: a difference; 2:
refused, or a run failed.
"""
from __future__ import annotations

import contextlib
import decimal
import difflib
import fnmatch
import json
import hashlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import (Any, Callable, Dict, Iterator, List, Mapping, NamedTuple,
                    Optional, Sequence, Tuple)

from taxjson.lib.exit_codes import EXIT_FAILURE, killed_by
from taxjson.lib import clean as _clean
from taxjson.lib import versions as vs

COMMAND = "compare-versions"
# The top-level keys of a JSON file that say when it was written or
# which build wrote it: never a difference. Top level only, where the
# writers put them (`generated_at`: the reports', the radar's and the
# report model's stamp; `taxjson`: the build record, lib/channels
# running_build, as a lock and a snapshot hold it): the same word
# deeper is a key of the user's data (an account named so).
VOLATILE_KEYS = frozenset(("generated_at", "taxjson"))
# What a run writes, by area: the folders compared, in this order.
EXPORTS = "exports"
AREAS = (_clean.REPORTS, _clean.WORK, EXPORTS)
AREA_HEADINGS = {_clean.REPORTS: "REPORTS", _clean.WORK: "WORK",
                 EXPORTS: "EXPORTS"}
# The files of work/ that are NOT a run's results: (pattern of the path
# inside work/, kind, why). Everything else there is compared, so a file
# a release starts to write is compared from its first day.
NOT_RESULTS: Tuple[Tuple[str, str, str], ...] = (
    (f"{_clean.DEPS}/*", "records",
     "the run's dependency records: hashes of what each file was built "
     "from and of the code"),
    (_clean.FILES_WRITTEN, "records",
     "the run's list of the files it wrote: a hash of each"),
    (f"{_clean.COMPARE}/*", "snapshots",
     "the reports of earlier runs, kept for `tjs compare`"),
    ("*.lock", "locks", "a lock a command holds while it runs"),
    (_clean.FINGERPRINT, "fingerprints",
     "what the run read, with the code's own fingerprint"),
    (".inputs_fingerprint.set_aside.json", "fingerprints",
     "the same record, set aside by a run that did not finish"),
    ("*_inputs.fingerprint", "fingerprints",
     "an account's input files and their hashes"),
    # The .state files that are stamps: what a stage read, kept to know
    # when to rebuild. Every other .state file is a finding of the run
    # that later commands read (cross_listings, dated_events, similar,
    # split_readings, xlist_loss_radar, <account>_symbol_codes,
    # <account>_<broker>_listing_suffix): compared.
    ("radar_today.state", "stamps",
     "the day the wash radar counts its windows from: today's date"),
    ("*_ib_project.state", "stamps",
     "the project's other IB statements an account's IB parse read"),
    ("*_ib_tt.state", "stamps", "the .tt lines the IB parse read"),
    ("*_crypto_ticker_map.state", "stamps",
     "the map's CRYPTO lines the crypto price fill read"),
    ("missing_history.state", "stamps",
     "the OPENING cost=unknown lines a stage read"),
    (_clean.FILED_CHECK, "stamps",
     "`tjs check-filed`'s last verdicts: no run writes it"),
    ("*.list", "stamps", "the files or lines a stage read, for the same"),
    (".to_base.start", "stamps", "the first day the rates were asked for"),
    (".to_base.asked", "stamps", "when the rates' source last answered"),
    (_clean.CHECKLIST_RESULTS, "stamps", "the checklist's last verdicts"),
    ("*.diag", "messages",
     "a stage's messages (its captured stderr); what matters of them is "
     "in the reports"),
    (_clean.CLOSE_CACHE, "caches", "fetched prices, copied in"),
    (_clean.PRICE_CACHE, "caches", "fetched prices, copied in"),
    (_clean.HISTORY_CACHE, "caches", "fetched prices, copied in"),
    (_clean.SLIP_KEY_SALT, "caches", "the slip key's salt, copied in"),
    (_clean.WATCH_STATE, "caches", "`tjs watch`'s baseline, copied in"),
    ("*.part", "temps", "a writer's temporary file"),
)
# What a run's messages are compared without: (pattern, what stands in
# its place). Only the clock of the RUN, by its known phrasing; none is
# known: no message of a run states the time it ran or how long it
# took, and a date with a time or "N seconds" in a message is data (a
# trade's timestamp, a window). An entry is added here, by its
# phrasing, when a release prints one.
MESSAGE_MASKS: Tuple[Tuple["re.Pattern[str]", str], ...] = ()
# A line of a run's output that starts a message to compare: a warning
# or an error, as this release and the older ones label them, at the
# margin or indented (a stage's relayed `  warning: ...`).
MESSAGE_RE = re.compile(
    r"^\s*(?:(?:Warning|Error|WARNING|ERROR|warning|error):"
    r"|[\w./-]+(?: [\w-]+)?: (?:error|warning):)")
# A line that starts another entry of a run's console (docs/output-
# style.md, The run's console): a message ends before it.
ENTRY_RE = re.compile(r"^(?:==> |Info: |Warning: |Error: )")
# The messages of one run the default view lists (--details: all).
MESSAGES_SHOWN = 3
# The one line every result carries on what no run writes.
NOT_COMPARED = ("what a command computes when it runs (tjs sum, tjs "
                "gains-cra, tjs t1135, tjs estimate, tjs form-export)")
# The values of one file the default view lists (--details: all), the
# lines of one file's diff --details prints, and the longest value a
# table cell shows whole.
VALUES_SHOWN = 5
DIFF_LINES = 200
CELL = 40
# The longest list two JSON arrays of different lengths are lined up
# exactly by (longer: difflib's quicker heuristic; every difference is
# still listed, the pairing may be coarser).
ALIGN_EXACT = 2000
# The error lines of a failed run that are shown.
ERRORS_SHOWN = 8
# What a run gets from the caller's environment besides what child_env
# sets: the language and time zone it prints and dates with, the temp
# folder, the local zone setting and the user's layouts folder.
PASS_ENV = ("LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
            "TAXJSON_LOCAL_TZ", "TAXJSON_LAYOUTS")
# The temporary folder's name and the marker file in it.
PREFIX = "taxjson-compare-"
MARKER = ".taxjson-compare.json"
# The kept folders a later run names one by one (more: their count).
KEPT_NAMED = 3
A, B = "a", "b"


class CompareVersionsError(ValueError):
    """A refusal, exit 2: its headline and the detail lines."""

    def __init__(self, text: str, *details: str):
        super().__init__(text)
        self.text = text
        self.details = tuple(details)


class Side(NamedTuple):
    """One version to run: the name it was given by, its launcher (run
    by this path), the PATH entry and name a `tjs use` of it sets (None:
    the default), the kind of install and what `tjs --version` said."""
    name: str
    exe: Path
    bindir: Optional[Path]
    use: Optional[str]
    kind: str
    version: str
    commit: Optional[str]
    modified: Optional[bool]
    unchecked: bool

    @property
    def label(self) -> str:
        return (self.name if self.name == f"v{self.version}"
                else f"{self.name} (taxjson {self.version})")

    def record(self) -> Dict[str, Any]:
        return {"name": self.name, "version": self.version,
                "kind": self.kind, "path": str(self.exe),
                "commit": self.commit, "modified": self.modified,
                "checked": not self.unchecked}


# ------------------------------------------------------------ the sides
def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def child_env(use: Optional[str], bindir: Optional[Path], home: Path,
              env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """The whole environment of a version's `tjs`: nothing of the
    caller's but PASS_ENV and PATH. PATH as a `tjs use` of that version
    leaves it (lib/versions `switched_env`: its bin folder first, so a
    `tjs` it starts by name is itself), HOME the private one, offline,
    unwrapped. No TAXJSON_VERSION, no shim variable."""
    env = _env(env)
    out = {k: env[k] for k in PASS_ENV if env.get(k)}
    for var, val in vs.switched_env(use, bindir, env).items():
        if val is not None:
            out[var] = val
    out.update(HOME=str(home), TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0")
    return out


def _said_version(exe: Path, cenv: Mapping[str, str]) -> str:
    """What `<launcher> --version` says (`taxjson X.Y.Z` -> `X.Y.Z`)."""
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True,
                           text=True, env=dict(cenv), timeout=300,
                           stdin=subprocess.DEVNULL, cwd=cenv["HOME"])
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CompareVersionsError(
            f"{exe} --version could not be run ({e})",
            "Nothing was copied or run.") from None
    words = r.stdout.split()
    if r.returncode != 0 or not words:
        last = (r.stderr.strip().splitlines() or ["no output"])[-1]
        raise CompareVersionsError(
            f"{exe} --version failed (exit {r.returncode}): {last}",
            "Nothing was copied or run.")
    return words[-1]


def _default_side(env: Mapping[str, str]) -> Tuple[Path, Optional[Path],
                                                   Optional[str], Dict[str, Any]]:
    tag = vs.default_tag(env)
    if tag is None and vs._pointer(vs.DEFAULT_FILE, env) is not None:
        # A default's file that names no version is no "no default": the
        # tjs on PATH is not taken for it.
        raise CompareVersionsError(
            f"default is not run: {vs.versions_dir(env) / vs.DEFAULT_FILE} "
            f"is damaged (not one line naming a version)",
            "Write it again: tjs default vX.Y.Z; or name an installed "
            "version (`tjs versions` lists them).",
            "Nothing was copied or run.")
    if tag is not None:
        # The default: the copy the default file names, checked as any
        # copy (installed, still its release).
        _n, bindir = vs.resolve(tag, env)
        assert bindir is not None
        found = vs.launcher_in(bindir)
        if found is None:
            raise vs.VersionsError(f"{tag} has no tjs in {bindir}")
        return found, bindir, tag, vs.install_of(found, env)
    # No default set (the old layout): the tjs on PATH outside any use.
    exe = vs.first_tjs(vs.clean_path(env))
    if exe is None:
        raise CompareVersionsError(
            "no default to run: none is set (tjs default vX.Y.Z), and "
            "there is no `tjs` on PATH outside a `tjs use`",
            "Name an installed version (`tjs versions` lists them).")
    inst = vs.install_of(exe, env, git=True)
    if inst["kind"] == vs.COPY:
        tag = str(inst["version"])
        _n, bindir = vs.resolve(tag, env)       # (still its release)
        return exe, bindir, tag, inst
    if inst["kind"] == "production copy" and inst["modified"]:
        raise CompareVersionsError(
            f"default is not run: tracked files of the production copy "
            f"are modified ({inst['dir']}): not a release as published",
            "Install the release side by side and name it: tjs install "
            "vX.Y.Z")
    return exe, None, None, inst


def side(name: str, home: Path,
         env: Optional[Mapping[str, str]] = None) -> Side:
    """The version `name` to run (see the module's text), its
    `--version` asked through its launcher. CompareVersionsError when it
    is not installed (naming `tjs install`), is not its release any
    more, or says another version than its copy is marked as."""
    env = _env(env)
    name = (name or "").strip()
    commit: Optional[str] = None
    modified: Optional[bool] = None
    unchecked = False
    try:
        if name == vs.DEFAULT:
            exe, bindir, use, inst = _default_side(env)
            kind = str(inst["kind"] or "other")
            commit, modified = inst["commit"], inst["modified"]
        else:
            use, bindir = vs.resolve(name, env)
            if use is None or bindir is None:
                raise vs.VersionsError("no version named")
            found = vs.launcher_in(bindir)
            if found is None:
                raise vs.VersionsError(f"{use} has no tjs in {bindir}")
            exe = found
            kind = "development checkout" if use == vs.DEV else vs.COPY
            if use == vs.DEV:
                at = vs.checkout_at(bindir.parent.parent)
                commit, modified = at["commit"], at["modified"]
            else:
                name = use
                unchecked = vs.unchecked_note(use, env) is not None
    except vs.VersionsError as e:
        raise CompareVersionsError(
            e.text, *e.details,
            f"A version is an installed release (vX.Y.Z), {vs.DEV} or "
            f"{vs.DEFAULT}: `tjs versions` lists them. Nothing was copied "
            f"or run.") from None
    said = _said_version(exe, child_env(use, bindir, home, env))
    if kind == vs.COPY and vs.tag_of(said) != (use or name):
        raise CompareVersionsError(
            f"{name} is not run: its tjs --version says {said} ({exe})",
            f"Build it again: tjs uninstall {use or name}, then tjs install "
            f"{use or name}", "Nothing was copied or run.")
    return Side(name, exe, bindir, use, kind, said, commit, modified,
                unchecked)


def sides(a: str, b: str, home: Path,
          env: Optional[Mapping[str, str]] = None) -> Tuple[Side, Side]:
    """Both versions, each found before anything is copied; the same
    one twice (by name, or two names of one install) is refused."""
    vs.posix_only(f"tjs {COMMAND}")
    sa, sb = side(a, home, env), side(b, home, env)
    same = sa.name == sb.name
    try:
        same = same or sa.exe.resolve() == sb.exe.resolve()
    except OSError:
        pass
    if same:
        raise CompareVersionsError(
            f"{a} and {b} are one install ({sa.exe}): nothing to compare",
            "Name two versions: `tjs versions` lists what is installed.")
    return sa, sb


# -------------------------------------------------------------- the copy
def _inside(p: Path, top: Path) -> bool:
    try:
        p.resolve().relative_to(top.resolve())
        return True
    except (OSError, ValueError):
        return False


def _exports_of(proj: Path) -> Optional[Path]:
    """The folder `exports_dir` names for the project `proj`, or None."""
    from taxjson.lib import project_layout as PL
    try:
        p = PL.exports_folder(proj)
    except (OSError, PL.LayoutError):
        return None
    return None if p is None else Path(os.path.abspath(p))


def refuse_temp_inside(root: Path) -> None:
    """The temporary folder must not be inside what is copied (TMPDIR
    set to a folder of the project): the copy would be made inside the
    project, and of itself. Refused before any folder is made."""
    from taxjson.lib import compare as snap
    sources = [s for s, _rel in snap.full_sources(Path(root).resolve())
               if s.is_dir()]

    def check(tmp: Path) -> None:
        for src in sources:
            if _inside(tmp, src):
                raise CompareVersionsError(
                    f"the temporary folder {tmp} is inside {src}, which "
                    f"the copy is made of",
                    "Set TMPDIR to a folder outside the project (TMPDIR="
                    f"/tmp tjs {COMMAND} ...). Nothing was written, "
                    f"copied or run.")
    # The folders the environment names first, by their names alone:
    # tempfile tries a folder by writing a file in it.
    for var in ("TMPDIR", "TEMP", "TMP"):
        named = os.environ.get(var)
        if named and os.path.isdir(named):
            check(Path(os.path.abspath(named)))
    check(Path(tempfile.gettempdir()))


def _copy_work_kept(work: Path, dst: Path) -> None:
    """From work/, only what no run can make again (lib/clean
    `kept_why`), the lock files aside."""
    try:
        if work.is_symlink() or not work.is_dir():
            return
        names = sorted(os.listdir(work))
    except OSError:
        return
    for n in names:
        p = work / n
        is_dir = p.is_dir() and not p.is_symlink()
        if n.endswith(".lock") or _clean.kept_why(n, is_dir) is None:
            continue
        dst.mkdir(parents=True, exist_ok=True)
        if is_dir:
            shutil.copytree(p, dst / n, symlinks=True)
        else:
            shutil.copy2(p, dst / n, follow_symlinks=False)


def _link_problem(top: Path, leaving: Sequence[str], sources: Sequence[Path]
                  ) -> CompareVersionsError:
    """The refusal of links that do not stay in the copy: one written
    as an absolute path to a place inside the project (in the copy it
    still names the real one), and one that leads out of the project."""
    into = []
    for rel in leaving:
        try:
            target = os.readlink(top / rel)
        except OSError:
            target = ""
        if os.path.isabs(target) and any(_inside(Path(target), s)
                                         for s in sources):
            into.append(rel)
    out = [rel for rel in leaving if rel not in into]

    def names(items: Sequence[str]) -> str:
        return ", ".join(items[:6]) + (
            f" +{len(items) - 6} more" if len(items) > 6 else "")
    if out:
        return CompareVersionsError(
            f"the project holds a link that leads out of it: {names(out)}",
            "A run in the copy would read, and could write, what the "
            "link leads to. Make it a folder or a file of the project. "
            "Nothing was run.")
    return CompareVersionsError(
        f"the project holds a link written as an absolute path to a "
        f"place inside it: {names(into)}",
        "In the copy such a link still names the real place: a run "
        "there would read, and could write, your project. Write it as "
        "a relative link, or make it a folder or a file. Nothing was "
        "run.")


def named_files(root: Path) -> List[Tuple[str, str]]:
    """(key, value) of what the project names by a path and a run reads,
    beyond the folders lib/compare `full_sources` copies:
    `[settings] prior_year_record` (the prior year's lock), and for a
    filed, frozen year the places its own lock's frozen record names
    (`inputs_dir`, `tobase_map`: the shared folder and map the frozen
    inputs came from, which the run reads to say what changed there
    since the year was filed; pipeline/run `_frozen_shared_src`; a year
    frozen as a single folder and then moved: the inputs/ beside the
    year folders, lib/project_layout `migrated_shared_inputs`).
    Not `[accounts.NAME] holdings`: a run reads whether the key is set
    (lib/first_run `unchecked_accounts`), never the files (`tjs sanity`
    does). (The settings that name a folder, and tobase_map, are bound
    to the project and the folder holding it by lib/project_layout,
    and checked after the copy.)"""
    from taxjson.lib import project_layout as PL
    from taxjson.project.settings import settings_of
    settings = settings_of(PL.read_config_soft(root))
    out: List[Tuple[str, str]] = []
    v = settings.prior_year_record
    if isinstance(v, str) and v.strip():
        out.append(("[settings] prior_year_record", v.strip()))
    lock = root / "filed" / f"{settings.year}.json"
    try:
        doc = json.loads(lock.read_text(encoding="utf-8"))
        fz = doc.get("frozen") if isinstance(doc, dict) else None
    except (OSError, ValueError):
        fz = None
    if isinstance(fz, dict) and not fz.get("partial"):
        where = f"{lock.relative_to(root).as_posix()} (frozen)"
        for k in ("inputs_dir", "tobase_map"):
            v = fz.get(k)
            if isinstance(v, str) and v.strip():
                out.append((f"{where} {k}", v.strip()))
        moved = PL.migrated_shared_inputs(root, fz)
        if moved is not None:
            out.append((f"{where} inputs", os.path.relpath(moved, root)))
    return out


def _copy_named_files(root: Path, top: Path,
                      ignore: Optional[Callable[[str, List[str]], List[str]]]
                      = None) -> None:
    """What `named_files` names, into the place of the copy its path
    names, read as the project reads it: through the real file system
    (a link on the way is followed), and the content found there is
    what is copied (a file, never a link to one). Refused, naming the
    key, the path and what to do: an absolute path (a run in the copy
    would read the real place), a file that is, in truth, outside the
    project and the folder holding it (the copy has no place for it),
    and a path whose letters and whose file disagree (`..` after a
    linked folder). What is not there in the project is not there in
    the copy either."""
    reach = Path(os.path.realpath(root.parent))
    for key, value in named_files(root):
        said = f"{key} = {value!r}"
        if os.path.isabs(os.path.expanduser(value)):
            if not os.path.exists(os.path.expanduser(value)):
                continue
            raise CompareVersionsError(
                f"{said} is an absolute path",
                "A run in the copy would read the real place. Write it "
                "relative to the project (prior_year_record = "
                "\"../2023/filed/2023.json\"). Nothing was run.")
        if not os.path.exists(root / value):
            continue
        real = Path(os.path.realpath(root / value))
        lexical = Path(os.path.normpath(root / value))
        rel = os.path.relpath(lexical, root.parent)
        if (not _inside(real, reach) or rel == os.pardir
                or rel.startswith(os.pardir + os.sep)):
            raise CompareVersionsError(
                f"{said} names {real}, outside the project and the folder "
                f"holding it",
                "The copy has no place for it, and both versions would "
                "run without it. Put the file in the project or beside "
                "it. Nothing was run.")
        if Path(os.path.realpath(lexical)) != real:
            raise CompareVersionsError(
                f"{said} reaches {real} through a link and back up (..)",
                f"In the copy those letters would name another place. "
                f"Write the path the file is at: "
                f"{os.path.relpath(real, os.path.realpath(root))!r}. "
                f"Nothing was run.")
        dst = top / rel
        if os.path.islink(dst):
            os.unlink(dst)      # (the link the tree's copy kept: its
            #                      target's content goes in its place)
        elif os.path.lexists(dst):
            continue            # (copied with the tree already)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if real.is_dir():
            shutil.copytree(real, dst, symlinks=True, ignore=ignore)
        else:
            shutil.copy2(real, dst)


def _dangling(top: Path, root: Path) -> List[str]:
    """The user's own paths of the links that resolve in the project and
    not in its copy (their target is in no folder that is copied): a
    run in the copy would not find what a run in the project reads."""
    out = []
    for folder, dirs, names in os.walk(top):
        for n in dirs + names:
            p = Path(folder) / n
            if not p.is_symlink() or os.path.exists(p):
                continue
            mine = root.parent / p.relative_to(top)
            if os.path.exists(mine):
                out.append(str(mine))
    return sorted(out)


def copy_project(root: Path, top: Path) -> Path:
    """The project `root` copied under `top` as lib/compare's full
    snapshot lays it out, without what a run generates (reports/, work/
    but for `_copy_work_kept`, the logs, the snapshots, the folder
    `exports_dir` names); the project's folder in the copy.
    CompareVersionsError when the copy would not stand alone (a link or
    a setting leading out of it) or cannot be made."""
    from taxjson.lib import compare as snap
    from taxjson.lib import project_layout as PL
    from taxjson.lib.command_log import LOGS
    root = Path(root).resolve()
    out_of = {(root / _clean.WORK).absolute(), (root / _clean.REPORTS).absolute(),
              (root / LOGS).absolute(), PL.snapshots_folder(root).absolute()}
    exports = _exports_of(root)
    if exports is not None:
        out_of.add(exports)

    def left_out(folder: str, names: List[str]) -> List[str]:
        here = Path(folder)
        return [n for n in names
                if n in snap.FULL_LEFT_OUT
                or (n.startswith(".") and n.endswith(".lock"))
                or (here / n).absolute() in out_of]
    proj = top / root.name
    try:
        sources = snap.full_sources(root)
        for src, rel in sources:
            if src.absolute() in out_of:
                continue
            dst = proj if src == root else top / rel
            if src.is_dir():
                shutil.copytree(src, dst, symlinks=True, ignore=left_out,
                                dirs_exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        _copy_work_kept(root / _clean.WORK, proj / _clean.WORK)
        _copy_named_files(root, top, left_out)
        leaving = snap.links_leaving(top)
        dangling = _dangling(top, root)
        named = [("inputs_dir", PL.inputs_dir(proj)),
                 ("holdings_dir", PL.holdings_folder(proj)),
                 ("exports_dir", PL.exports_folder(proj)),
                 ("tobase_map", PL.tobase_map_path(proj))]
    except (OSError, shutil.Error, PL.LayoutError) as e:
        why = (e.args[0][0][2] if isinstance(e, shutil.Error) and e.args
               and isinstance(e.args[0], list) and e.args[0] else str(e))
        raise CompareVersionsError(
            f"the project could not be copied: {why}",
            "Nothing was run.") from None
    if leaving:
        raise _link_problem(top, leaving, [s for s, _r in sources])
    if dangling:
        raise CompareVersionsError(
            "the project holds a link whose target is in no folder that "
            "is copied: " + ", ".join(dangling[:6])
            + (f" +{len(dangling) - 6} more" if len(dangling) > 6 else ""),
            "A run in the copy would not find what the link leads to. "
            "Put the file itself where the link is (or its target in "
            "the project, or in a folder beside it that a setting "
            "names). Nothing was run.")
    outside = [key for key, p in named if p is not None
               and not _inside(p, top)]
    if outside:
        raise CompareVersionsError(
            f"[settings] {', '.join(outside)} in taxjson.toml names a "
            f"place the copy does not hold",
            "A run in the copy would read, and could write, the real "
            "one. A path inside the project, or beside it as `tjs init` "
            "lays the years out (\"../inputs\"), is copied. Nothing was "
            "run.")
    return proj


def private_home(home: Path) -> None:
    """A HOME for the runs: a copy of the user's two rate caches
    (lib/rate_cache, lib/crypto_prices `CACHE_FILE`: what an offline run
    reads its rates and crypto prices from) and of their
    generic-importer layouts (~/.config/taxjson/layouts), nothing else.
    A run writes its caches back; here it writes the copy."""
    from taxjson.lib import crypto_prices, rate_cache
    from taxjson.lib.brokerages.generic import LAYOUTS_DIR
    from taxjson.lib.project_layout import user_config_dir
    real = Path.home()
    home.mkdir(parents=True, exist_ok=True)
    try:
        for cache in (rate_cache.CACHE_FILE, crypto_prices.CACHE_FILE):
            src = Path(cache)
            if src.is_file():
                shutil.copy2(src, home / src.name)
        layouts = user_config_dir() / LAYOUTS_DIR
        if layouts.is_dir():
            shutil.copytree(layouts, home / layouts.relative_to(real))
    except (OSError, shutil.Error, ValueError) as e:
        raise CompareVersionsError(
            f"the rate caches and layouts of {real} could not be copied "
            f"for the runs: {e}", "Nothing was run.") from None


def tree_hashes(top: Path, skip: Sequence[Path] = ()) -> Dict[str, str]:
    """{path under `top`: what it is} of every file, link and folder
    there, the folders `skip` aside: a file's mode and sha256, a link's
    target, a folder's mode (its path ends with `/`). No link is
    followed."""
    out: Dict[str, str] = {}
    skipped = {os.path.abspath(p) for p in skip}
    for folder, dirs, names in os.walk(top):
        dirs[:] = sorted(d for d in dirs
                         if os.path.abspath(os.path.join(folder, d))
                         not in skipped)
        for n in sorted(names + dirs):
            p = Path(folder) / n
            rel = p.relative_to(top).as_posix()
            st = os.lstat(p)
            mode = f"{stat.S_IMODE(st.st_mode):o}"
            if stat.S_ISLNK(st.st_mode):
                out[rel] = f"link -> {os.readlink(p)}"
            elif stat.S_ISDIR(st.st_mode):
                out[rel + "/"] = f"folder {mode}"
            elif stat.S_ISREG(st.st_mode):
                out[rel] = (f"{mode} "
                            f"{hashlib.sha256(p.read_bytes()).hexdigest()}")
    return out


def written(before: Mapping[str, str], after: Mapping[str, str]
            ) -> Dict[str, Tuple[str, str]]:
    """{path: (what happened, what it is now)} between two
    `tree_hashes`: `added`, `removed`, `changed` (a file's content, a
    link's target) or `mode changed` (its mode alone; a folder's)."""
    out = {}
    for name in sorted(set(before) | set(after)):
        was, now = before.get(name), after.get(name)
        if now is None:
            out[name] = ("removed", "")
        elif was is None:
            out[name] = ("added", now)
        elif was != now:
            same = was.split(" ")[1:] == now.split(" ")[1:]
            out[name] = ("mode changed" if same or name.endswith("/")
                         else "changed", now)
    return out


def messages(text: str) -> List[str]:
    """The warnings and errors of a run's output, each WHOLE: the line
    that starts it (MESSAGE_RE) and the lines under it up to a blank
    line or the next entry (ENTRY_RE, MESSAGE_RE), joined by newlines;
    without the run's clock (MESSAGE_MASKS) and with the command's old
    name read as `tjs` (lib/compare `normalized`), in the run's order."""
    from taxjson.lib.compare import normalized
    out: List[List[str]] = []
    open_ = False
    for ln in text.splitlines():
        ln = ln.rstrip()
        if MESSAGE_RE.match(ln):
            out.append([ln])
            open_ = True
        elif not ln.strip() or ENTRY_RE.match(ln):
            open_ = False
        elif open_:
            out[-1].append(ln)
    done = []
    for lines in out:
        msg = "\n".join(lines)
        for pattern, stand_in in MESSAGE_MASKS:
            msg = pattern.sub(stand_in, msg)
        done.append(normalized(msg.encode("utf-8", "replace")))
    return done


# -------------------------------------------------------------- the runs
def _error_lines(text: str, strict: bool = False) -> List[str]:
    """A run's own error lines (`Error: ...`, `tjs run: error: ...`,
    `taxjson: stopped ...`); none and not `strict`: its last lines."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    found = [ln for ln in lines
             if ln.startswith("Error:") or ": error:" in ln[:60]
             or ln.startswith("taxjson: stopped")]
    if strict:
        return found
    return (found or lines[-3:])[-ERRORS_SHOWN:]


# When this process dies without a word (SIGKILL), the run must not go
# on writing a copy nobody will remove. Two guards: on Linux the kernel
# signals the run itself (`_die_with_parent`, set in the child before
# it starts); everywhere a watcher, a `sh` reading a pipe only this
# process holds, kills the run's whole process group when the pipe
# closes without the word that all is well (`_watch`).
_WATCHER = 'read -r word; [ "$word" = done ] || kill -s KILL -- "-$1"'
_PR_SET_PDEATHSIG = 1
try:
    import ctypes
    _LIBC: Any = (ctypes.CDLL(None, use_errno=True)
                  if sys.platform.startswith("linux") else None)
except (ImportError, OSError):          # pragma: no cover
    _LIBC = None


def _die_with_parent(parent: int) -> Callable[[], None]:
    """What the run's child does before it starts (Linux): ask the
    kernel for SIGKILL when the parent dies, then stop if it is gone
    already (the race between the fork and the ask)."""
    def setup() -> None:
        if _LIBC is None:
            return
        try:
            _LIBC.prctl(_PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0)
        except (OSError, AttributeError, ValueError):
            return
        if os.getppid() != parent:
            os._exit(EXIT_FAILURE)
    return setup


def _watch(pgid: int) -> Optional["subprocess.Popen[bytes]"]:
    """The watcher of the run's process group `pgid` (see _WATCHER);
    None when it cannot be started (the kernel's guard stands alone)."""
    try:
        return subprocess.Popen(
            ["/bin/sh", "-c", _WATCHER, "sh", str(pgid)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
            close_fds=True, cwd="/")
    except OSError:
        return None


def _unwatch(w: Optional["subprocess.Popen[bytes]"]) -> None:
    if w is None or w.stdin is None:
        return
    try:
        w.stdin.write(b"done\n")
        w.stdin.close()
        w.wait(timeout=10)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def _stop_group(proc: "subprocess.Popen[bytes]") -> None:
    """Stop the run and what it started: SIGTERM to its process group,
    ten seconds, then SIGKILL in every case (a stage may outlive the
    run, and a second Ctrl-C ends the wait at once: nothing is left
    running when this returns)."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt, _Stopped):
        pass                            # (a second Ctrl-C too)
    while True:
        try:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
            return
        except KeyboardInterrupt:
            continue


def _run_child(argv: Sequence[str], cwd: Path, cenv: Mapping[str, str],
               log: Path) -> int:
    """One `tjs run`, its output in `log`. The child leads a process
    group of its own, so that when this command is stopped the run and
    the stages it started are stopped with it (`_stop_group`) before the
    copy is removed, and when this command is killed the guards above
    stop them."""
    from taxjson.lib.safe_write import open_new
    with open_new(log, binary=True) as out:
        try:
            proc = subprocess.Popen(
                list(argv), cwd=str(cwd), env=dict(cenv), stdout=out,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=_die_with_parent(os.getpid()))
        except (OSError, subprocess.SubprocessError) as e:
            out.write(f"Error: could not start {argv[0]} ({e})\n".encode())
            return 127
        watcher = None
        try:
            watcher = _watch(proc.pid)
            return proc.wait()
        except BaseException:
            _stop_group(proc)
            raise
        finally:
            _unwatch(watcher)


def run_side(s: Side, proj: Path, home: Path, kept: Path,
             env: Optional[Mapping[str, str]] = None, *,
             top: Optional[Path] = None,
             base: Optional[Mapping[str, str]] = None,
             home_base: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """A full `tjs run` of version `s` in the copy `proj`; its work/,
    reports/ and the folder `exports_dir` names are then moved to `kept`
    (work/, reports/, exports/) beside the run's output (run.out).
    {"failed": None, "errors": the `Error:` lines it printed all the
    same, "messages": its warnings and errors (`messages`), "inputs":
    what it wrote in the copy besides those folders and its log
    (`written` against the pristine copy's `base`), "home": the files
    of its private HOME it wrote} when it completed and wrote reports,
    else {"failed": the exit code, why, its error lines}."""
    kept.mkdir(parents=True)
    log = kept / "run.out"
    cenv = child_env(s.use, s.bindir, home, env)
    said = _said_version(s.exe, cenv)
    if said != s.version:
        return {"failed": {"exit": None, "errors": [],
                           "why": f"its tjs --version now says {said}, "
                                  f"not {s.version}"}}
    exports = _exports_of(proj)
    code = _run_child([str(s.exe), "run"], proj, cenv, log)
    moves = [(proj / _clean.WORK, _clean.WORK),
             (proj / _clean.REPORTS, _clean.REPORTS)]
    if exports is not None:
        moves.append((exports, EXPORTS))
    for src, name in moves:
        if src.is_dir() and not src.is_symlink():
            shutil.move(str(src), str(kept / name))
    text = log.read_text(encoding="utf-8", errors="replace")
    if code != 0:
        return {"failed": {"exit": code, "errors": _error_lines(text),
                           "why": f"`tjs run` failed (exit {code})"}}
    files, _left = outputs(kept)
    if not any(k.startswith(_clean.REPORTS + "/") for k in files):
        return {"failed": {"exit": code, "errors": _error_lines(text),
                           "why": "`tjs run` ended with exit 0 and wrote "
                                  "no report"}}
    from taxjson.lib.command_log import LOGS
    wrote: Dict[str, Tuple[str, str]] = {}
    if top is not None and base is not None:
        # (work/, reports/ and the exports were moved to `kept` above)
        wrote = written(base, tree_hashes(top, [proj / LOGS,
                                                proj / _clean.WORK]))
    wrote_home = (written(home_base, tree_hashes(home))
                  if home_base is not None else {})
    return {"failed": None, "errors": _error_lines(text, strict=True),
            "messages": messages(text), "inputs": wrote,
            "home": sorted(wrote_home)}


# -------------------------------------------------------- the comparison
def left_out_kind(rel: str) -> Optional[str]:
    """The kind of non-result the work/ file `rel` (its path inside
    work/) is (NOT_RESULTS), or None: it is compared."""
    for pattern, kind, _why in NOT_RESULTS:
        if fnmatch.fnmatchcase(rel, pattern):
            return kind
    return None


def outputs(kept: Path) -> Tuple[Dict[str, Path], Dict[str, int]]:
    """What a run wrote, as ({name: file} of what is compared, {kind:
    count} of what is left out). Compared: every file under reports/ and
    exports/ (a hidden file and a writer's temp aside: `hidden`,
    `temps`), and every file under work/ that is no named non-result
    (NOT_RESULTS). A link is never followed."""
    files: Dict[str, Path] = {}
    left: Dict[str, int] = {}
    for area in AREAS:
        top = kept / area
        for folder, dirs, names in os.walk(top):
            dirs.sort()
            for n in sorted(names):
                p = Path(folder) / n
                if p.is_symlink() or not p.is_file():
                    continue
                rel = p.relative_to(top).as_posix()
                if area == _clean.WORK:
                    kind = left_out_kind(rel)
                elif n.endswith(".part"):
                    kind = "temps"
                else:
                    kind = "hidden" if any(
                        part.startswith(".") for part in rel.split("/")) else None
                if kind is None:
                    files[f"{area}/{rel}"] = p
                else:
                    left[kind] = left.get(kind, 0) + 1
    return files, left


class _NotComparable(ValueError):
    """A file that cannot be compared as JSON values: it does not parse,
    names a key twice, or holds a number arithmetic cannot take."""


class _Constant(str):
    """NaN, Infinity or -Infinity written as a JSON number: never the
    same as a string of those letters."""


def _no_duplicates(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _NotComparable("a key written twice in one object")
    return out


def _load_json(data: bytes) -> Any:
    """The JSON document of `data`: numbers with a point or exponent as
    decimals (exactly as written), NaN and the infinities as constants,
    the top-level keys that only date the file or name the build gone
    (VOLATILE_KEYS). _NotComparable when it is no such document."""
    try:
        doc = json.loads(data.decode("utf-8"), parse_float=decimal.Decimal,
                         parse_constant=_Constant,
                         object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError, ArithmeticError) as e:
        raise _NotComparable(str(e)) from None
    if isinstance(doc, dict):
        doc = {k: v for k, v in doc.items() if k not in VOLATILE_KEYS}
    return doc


def _number(v: Any) -> bool:
    return isinstance(v, (int, decimal.Decimal)) and not isinstance(v, bool)


def _same(x: Any, y: Any) -> bool:
    """Two JSON values are the same: a number by its value (1 and 1.0
    are one number; no tolerance), anything else by type and value."""
    if _number(x) and _number(y):
        return bool(x == y)
    if type(x) is not type(y):
        return False
    if isinstance(x, dict):
        return (len(x) == len(y)
                and all(k in y and _same(v, y[k]) for k, v in x.items()))
    if isinstance(x, list):
        return len(x) == len(y) and all(map(_same, x, y))
    return bool(x == y)


def _key(v: Any) -> str:
    """An element's text, to line two lists up by."""
    def plain(o: Any) -> Any:
        if isinstance(o, dict):
            return {k: plain(w) for k, w in o.items()}
        if isinstance(o, list):
            return [plain(w) for w in o]
        if isinstance(o, _Constant):
            return ["#constant", str(o)]
        if _number(o):
            return f"#{decimal.Decimal(o).normalize()}"
        return o
    return json.dumps(plain(v), sort_keys=True)


def _walk(x: Any, y: Any, path: Tuple[Any, ...],
          out: List[Dict[str, Any]]) -> None:
    """The paths at which two JSON values differ, appended to `out`:
    {path, a, b}, with `a` or `b` left out where only the other side
    has the value. Two lists of the same length are compared element by
    element; of different lengths they are lined up first (an element
    only one has shifts no other). An index is the side's own (`a`'s
    when both have the element)."""
    if _same(x, y):
        return
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y), key=str):
            if k not in y:
                out.append({"path": [*path, k], A: x[k]})
            elif k not in x:
                out.append({"path": [*path, k], B: y[k]})
            else:
                _walk(x[k], y[k], (*path, k), out)
        return
    if isinstance(x, list) and isinstance(y, list):
        if len(x) == len(y):
            # (the same count: element by element, no lining up)
            codes: Sequence[Tuple[str, int, int, int, int]] = [
                ("replace", 0, len(x), 0, len(y))]
        else:
            codes = difflib.SequenceMatcher(
                None, [_key(v) for v in x], [_key(v) for v in y],
                autojunk=max(len(x), len(y)) > ALIGN_EXACT).get_opcodes()
        for op, i1, i2, j1, j2 in codes:
            if op == "equal":
                continue
            pairs = min(i2 - i1, j2 - j1)
            for n in range(pairs):
                _walk(x[i1 + n], y[j1 + n], (*path, i1 + n), out)
            for i in range(i1 + pairs, i2):
                out.append({"path": [*path, i], A: x[i]})
            for j in range(j1 + pairs, j2):
                out.append({"path": [*path, j], B: y[j]})
        return
    row: Dict[str, Any] = {"path": list(path), A: x, B: y}
    if _number(x) and _number(y):
        row["delta"] = decimal.Decimal(y) - decimal.Decimal(x)
    out.append(row)


def _json_values(da: bytes, db: bytes) -> List[Dict[str, Any]]:
    """The values at which two JSON files differ; _NotComparable when
    either is no JSON document that can be compared by value."""
    try:
        out: List[Dict[str, Any]] = []
        _walk(_load_json(da), _load_json(db), (), out)
        return out
    except (RecursionError, ArithmeticError) as e:
        raise _NotComparable(str(e)) from None


def _is_text(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _diff_file(name: str, pa: Path, pb: Path, la: str, lb: str
               ) -> Dict[str, Any]:
    """One file both runs wrote. The same bytes: identical, nothing
    parsed. Else, in this order: two JSON documents (whatever the
    file's suffix) by their values; two texts by their lines, the ones
    that only date the file aside (lib/compare `normalized`); anything
    else (a binary file, a JSON file that cannot be compared by value
    and is no text) by its bytes: it differs."""
    from taxjson.lib.compare import normalized
    da, db = pa.read_bytes(), pb.read_bytes()
    if da == db:
        return {"file": name, "status": "identical"}
    if da.lstrip()[:1] in (b"{", b"[") and db.lstrip()[:1] in (b"{", b"["):
        try:
            values = _json_values(da, db)
        except _NotComparable:
            pass
        else:
            if not values:
                return {"file": name, "status": "identical"}
            return {"file": name, "status": "differ", "kind": "json",
                    "values": values}
    if not (_is_text(da) and _is_text(db)):
        return {"file": name, "status": "differ", "kind": "binary",
                "bytes": {A: len(da), B: len(db)}}
    if normalized(da) == normalized(db):
        return {"file": name, "status": "identical"}
    diff = list(difflib.unified_diff(
        normalized(da, display=True).splitlines(keepends=True),
        normalized(db, display=True).splitlines(keepends=True),
        fromfile=f"{la}/{name}", tofile=f"{lb}/{name}", n=1))
    body = [ln for ln in diff[2:] if ln[:1] in ("+", "-")]
    return {"file": name, "status": "differ", "kind": "text",
            "lines": {A: sum(1 for ln in body if ln[0] == "-"),
                      B: sum(1 for ln in body if ln[0] == "+")},
            "diff": "".join(ln if ln.endswith("\n") else ln + "\n"
                            for ln in diff)}


def diff_runs(kept_a: Path, kept_b: Path, la: str, lb: str
              ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """(every compared file of the two runs with its status: `identical`,
    `differ`, `only-a`, `only-b`, by area: reports, work, exports; what
    was left out, by kind: the larger count of the two runs)."""
    (fa, left_a), (fb, left_b) = outputs(kept_a), outputs(kept_b)
    rows = []
    for name in sorted(set(fa) | set(fb),
                       key=lambda n: (AREAS.index(n.split("/", 1)[0]), n)):
        if name not in fb:
            rows.append({"file": name, "status": "only-a"})
        elif name not in fa:
            rows.append({"file": name, "status": "only-b"})
        else:
            rows.append(_diff_file(name, fa[name], fb[name], la, lb))
    left = {k: max(left_a.get(k, 0), left_b.get(k, 0))
            for k in sorted(set(left_a) | set(left_b))}
    return rows, left


# ----------------------------------------------------- the private folder
class _Stopped(BaseException):
    """SIGTERM or SIGHUP while the copy exists: unwinds like Ctrl-C, so
    the copy is removed."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _write_marker(tmp: Path, root: Path, kept: bool) -> Optional[str]:
    """The folder's marker: whose it is (this process, by pid and start
    time as lib/versions' lock names a process), for which project, and
    whether it was kept on purpose. The owner written, or None when
    `ps` does not say who this process is."""
    owner = vs.proc_id(os.getpid())
    doc = {"owner": owner, "pid": os.getpid(), "project": str(root),
           "kept": kept}
    from taxjson.lib.safe_write import write_atomic
    write_atomic(tmp / MARKER, json.dumps(doc) + "\n")
    return owner


def _marker_of(folder: Path) -> Optional[Dict[str, Any]]:
    """The marker of a folder this command made, read without following
    a link; None for anything else."""
    try:
        st = os.lstat(folder)
        mst = os.lstat(folder / MARKER)
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
                or not stat.S_ISREG(mst.st_mode) or mst.st_size > 65536):
            return None
        doc = json.loads((folder / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def owner_state(doc: Mapping[str, Any]) -> str:
    """`gone`, `alive` or `unknown` for the process a marker names. Gone
    only when that is known: no process has the pid, or `ps` answers
    (it names this very process) and gives the pid another start time.
    A marker without an owner's identity, and a `ps` that does not
    answer, are `unknown`: never taken for gone."""
    owner = doc.get("owner")
    try:
        pid = int(str(owner).split(" ", 1)[0]) if owner else int(doc["pid"])
    except (KeyError, TypeError, ValueError):
        return "unknown"
    if pid <= 0:
        return "unknown"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "gone"
    except OSError:
        pass                    # (another user's process: it exists)
    if not owner or vs.proc_id(os.getpid()) is None:
        return "unknown"
    return ("alive" if vs.proc_id(pid) == " ".join(str(owner).split())
            else "gone")


def sweep_leftovers(say: Callable[[str], None]) -> None:
    """The folders an earlier compare-versions left in the temporary
    folder (it was killed: nothing could remove them, and they hold a
    copy of real data): each of this user's that carries the marker and
    whose owner process is KNOWN to be gone is removed and named. One
    whose owner cannot be told (`owner_state`) is named and left; the
    ones kept with --keep are named in one line and left. A folder
    without the marker, another user's, a link, or one whose command
    still runs is not touched."""
    tmp = Path(tempfile.gettempdir())
    try:
        names = sorted(os.listdir(tmp))
    except OSError:
        return
    kept: List[str] = []
    for n in names:
        if not n.startswith(PREFIX):
            continue
        folder = tmp / n
        doc = _marker_of(folder)
        if doc is None:
            continue
        of = f" (of {doc.get('project')})" if doc.get("project") else ""
        if doc.get("kept") is True:
            kept.append(str(folder))
            continue
        state = owner_state(doc)
        if state == "gone":
            shutil.rmtree(folder, ignore_errors=True)
            say(f"! Removed the copy a stopped {COMMAND} left{of}: "
                f"{folder}" if not os.path.lexists(folder) else
                f"! Could not remove the copy a stopped {COMMAND} left"
                f"{of}: {folder}")
        elif state == "unknown":
            say(f"! A {COMMAND} folder{of} whose command may still run "
                f"(`ps` does not say) was left. If none runs: rm -r "
                f"{folder}")
    if len(kept) > KEPT_NAMED:
        say(f"! {len(kept)} copies kept by --keep are still in {tmp} "
            f"({PREFIX}*): remove the ones you are done with (rm -r)")
    elif kept:
        say(f"! Kept by --keep, still there: rm -r {' '.join(kept)}")


@contextlib.contextmanager
def _private_folder(root: Path, keep: bool, say: Callable[[str], None]
                    ) -> Iterator[Path]:
    """The temporary folder of one comparison (mode 0700, as mkdtemp
    makes it), marked as this command's, removed on the way out whatever
    ends the command: a return, an error, Ctrl-C, SIGTERM, SIGHUP (a
    SIGKILL: `sweep_leftovers`, the next time). `keep`: left there once
    it holds the copy, marked kept, its path said."""
    def stop(signum: int, _frame: Any) -> None:
        raise _Stopped(signum)
    old = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old[sig] = signal.signal(sig, stop)
        except (ValueError, OSError):       # (not the main thread)
            pass
    tmp = Path(tempfile.mkdtemp(prefix=PREFIX))
    try:
        if _write_marker(tmp, root, False) is None:
            say(f"! `ps` does not say which process this is: if this "
                f"command is killed, remove its folder yourself: rm -r "
                f"{tmp}")
        yield tmp
    finally:
        try:
            # (kept only once a run began: a refusal before any run
            # leaves nothing, with --keep too)
            if keep and (tmp / A).exists():
                _write_marker(tmp, root, True)
                say(f"Kept: {tmp} (a copy of your data, readable by you "
                    f"only: remove it when done)")
            else:
                shutil.rmtree(tmp, ignore_errors=True)
                if tmp.exists():
                    say(f"! Could not remove {tmp}: it holds a copy of "
                        f"your data. Remove it.")
        finally:
            for sig, handler in old.items():
                signal.signal(sig, handler)


def _fresh(src: Path, dst: Path, move: bool = False) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    if move:
        os.rename(src, dst)
    else:
        shutil.copytree(src, dst, symlinks=True)


# ------------------------------------------------------------ the command
def refuse_nothing(files: Sequence[Any], tmp: Path) -> None:
    """Never a verdict over nothing: no file of either run to compare
    (the folder was emptied under this command) is a refusal, exit 2."""
    if not files:
        raise CompareVersionsError(
            f"nothing to compare: the files of the two runs are gone "
            f"from {tmp}",
            "Another program removed them while this command ran. "
            "Nothing was compared: run it again.")


def _both_runs(doc: Dict[str, Any], sa: Side, sb: Side, tmp: Path,
               rel: Path, env: Mapping[str, str],
               step: Callable[[str], None]) -> bool:
    """Run A, then B, each on a fresh copy and a fresh private HOME;
    False (the failure in `doc`) as soon as one fails."""
    pristine, run = tmp / "pristine", tmp / "run"
    home_src, home = tmp / "home.pristine", tmp / "home"
    from taxjson.lib.command_log import LOGS
    # (the run's log, and work/, which holds only what was copied in and
    # is moved away whole with what the run wrote, are no inputs)
    base = tree_hashes(pristine, [pristine / rel / LOGS,
                                  pristine / rel / _clean.WORK])
    home_base = tree_hashes(home_src)
    for which, s, last in ((A, sa, False), (B, sb, True)):
        step(f"Running {s.label}: tjs run, offline, on the copy")
        try:
            _fresh(pristine, run, move=last)
            _fresh(home_src, home)
        except (OSError, shutil.Error) as e:
            raise CompareVersionsError(
                f"the copy could not be made ready for {s.name}: {e}",
                "Nothing was compared.") from None
        ran = run_side(s, run / rel, home, tmp / which, env, top=run,
                       base=base, home_base=home_base)
        if ran["failed"] is not None:
            doc["failed"] = {"side": which, "name": s.name, **ran["failed"]}
            doc["not_run"] = None if last else sb.name
            return False
        doc[which].update(errors=ran["errors"], home_written=ran["home"])
        doc["_ran"][which] = ran
    return True


def _only(a: Sequence[str], b: Sequence[str]) -> List[str]:
    """The lines of `a` that `b` does not have, counted (a line printed
    twice by one run and once by the other is there once), in order."""
    have: Dict[str, int] = {}
    for ln in b:
        have[ln] = have.get(ln, 0) + 1
    out = []
    for ln in a:
        if have.get(ln, 0) > 0:
            have[ln] -= 1
        else:
            out.append(ln)
    return out


def _beside_the_files(doc: Dict[str, Any]) -> None:
    """What the two runs did besides the files compared one by one,
    into `doc`: the warnings and errors only one of them printed
    (`messages`), and the files of the copy each wrote outside work/,
    reports/, the exports and its log (`inputs`: `differ` when the two
    did not write the same, `same` when they did)."""
    ran = doc.pop("_ran")
    ma, mb = ran[A]["messages"], ran[B]["messages"]
    doc["messages"] = {"only_a": _only(ma, mb), "only_b": _only(mb, ma),
                       "same": len(ma) - len(_only(ma, mb))}
    wa, wb = ran[A]["inputs"], ran[B]["inputs"]
    differ, same = [], []
    for name in sorted(set(wa) | set(wb)):
        if wa.get(name) == wb.get(name):
            same.append({"file": name, "change": wa[name][0]})
        else:
            how_a = wa[name][0] if name in wa else None
            how_b = wb[name][0] if name in wb else None
            # (both did the same thing to it, with another result: both
            # added it, with other content)
            differ.append({"file": name, A: how_a, B: how_b,
                           "contents_differ": how_a == how_b})
    doc["inputs"] = {"differ": differ, "same": same}


def compare(root: Path, a: str, b: str, *, keep: bool = False,
            env: Optional[Mapping[str, str]] = None,
            step: Callable[[str], None] = lambda _t: None,
            say: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    """The comparison document of versions `a` and `b` on a copy of the
    project `root` (see the module's text). `step`: told each step as
    it starts; `say`: told of a leftover or kept folder.
    CompareVersionsError: refused, nothing run. A failed run is in the
    document (`failed`, `compared` false), never an exception."""
    env = _env(env)
    root = Path(root).resolve()
    vs.posix_only(f"tjs {COMMAND}")
    refuse_temp_inside(root)
    sweep_leftovers(say)
    try:
        with _private_folder(root, keep, say) as tmp:
            home = tmp / "home"
            home.mkdir()        # (empty: for the two `--version` asks)
            sa, sb = sides(a, b, home, env)
            private_home(tmp / "home.pristine")
            doc: Dict[str, Any] = {
                A: {**sa.record(), "errors": []},
                B: {**sb.record(), "errors": []},
                "same_version": sa.version == sb.version,
                "compared": False, "different": None, "failed": None,
                "not_run": None, "counts": None, "areas": None,
                "left_out": None, "files": [], "messages": None,
                "inputs": None, "kept": None, "_ran": {}}
            step("Copying the project (work/, reports/ and the exports "
                 "are not copied: each version builds its own)")
            pristine = tmp / "pristine"
            pristine.mkdir()
            doc["kept"] = str(tmp) if keep else None
            rel = copy_project(root, pristine).relative_to(pristine)
            if not _both_runs(doc, sa, sb, tmp, rel, env, step):
                doc.pop("_ran")
                return doc
            step("Comparing what the two runs wrote")
            files, left = diff_runs(tmp / A, tmp / B, sa.name, sb.name)
            refuse_nothing(files, tmp)
            _beside_the_files(doc)
            counts = {k: sum(1 for f in files if f["status"] == k)
                      for k in ("identical", "differ", "only-a", "only-b")}
            areas = {x: sum(1 for f in files
                            if f["file"].startswith(x + "/")) for x in AREAS}
            doc.update(compared=True, files=files, counts=counts,
                       areas=areas, left_out=left,
                       different=bool(
                           len(files) != counts["identical"]
                           or doc["messages"]["only_a"]
                           or doc["messages"]["only_b"]
                           or doc["inputs"]["differ"]))
            return doc
    except _Stopped as e:
        # As the signal would have ended the command, the copy removed.
        signal.signal(e.signum, signal.SIG_DFL)
        os.kill(os.getpid(), e.signum)
        raise SystemExit(killed_by(e.signum)) from None


# ---------------------------------------------------------------- output
def _exact(v: Any) -> Any:
    """A compared value as --json carries it, exactly as written: an
    integer as it is, a decimal as a JSON number when a float holds
    exactly that value and as a string of its digits when none does, a
    NaN or infinity as {"constant": name}."""
    if isinstance(v, _Constant):
        return {"constant": str(v)}
    if isinstance(v, decimal.Decimal):
        try:
            f = float(v)
            if decimal.Decimal(repr(f)) == v:
                return f
        except (ValueError, OverflowError, ArithmeticError):
            pass
        return str(v)
    if isinstance(v, dict):
        return {k: _exact(w) for k, w in v.items()}
    if isinstance(v, (list, tuple)):
        return [_exact(w) for w in v]
    return v


def json_doc(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The --json document: `doc` with each compared value exactly as
    written (`_exact`) and each `delta` as a string of its digits."""
    def value(v: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: (_exact(w) if k in (A, B) else w) for k, w in v.items()}
        if "delta" in v:
            out["delta"] = format(v["delta"], "f")
        return out
    out = dict(doc)
    out["files"] = [dict(f, values=[value(v) for v in f["values"]])
                    if "values" in f else dict(f) for f in doc["files"]]
    return out


def path_text(path: Sequence[Any]) -> str:
    """A value's path as a person reads it: `summary.total`,
    `transactions[12].gain`."""
    out = ""
    for p in path:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out or "(the whole file)"


def _text(v: Any) -> str:
    """A compared value as text: a number with its digits grouped, a
    constant by its name, anything else as JSON."""
    if _number(v):
        return f"{v:,}"
    if isinstance(v, _Constant):
        return str(v)
    return json.dumps(_exact(v), sort_keys=True, ensure_ascii=False)


def _cells(row: Mapping[str, Any]) -> Tuple[str, str, bool]:
    """(a's text, b's text, cut) for the table: each whole when it is
    short; else both cut to the same window, which starts a little
    before their first difference, so two values that differ never show
    as one text. `...` marks what was cut."""
    ta = _text(row[A]) if A in row else "-"
    tb = _text(row[B]) if B in row else "-"
    if max(len(ta), len(tb)) <= CELL:
        return ta, tb, False
    same = 0
    for ca, cb in zip(ta, tb):
        if ca != cb:
            break
        same += 1
    start = max(0, min(same, max(len(ta), len(tb)) - 1) - CELL // 3)

    def cut(t: str) -> str:
        if len(t) <= CELL and not start:
            return t
        part = t[start:start + CELL]
        return (("..." if start else "") + part
                + ("..." if start + CELL < len(t) else ""))
    return cut(ta), cut(tb), True


def _change(row: Mapping[str, Any]) -> str:
    return f"{row['delta']:+,}" if "delta" in row else ""


def _names(items: Sequence[str], limit: int = 6) -> str:
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" +{len(items) - limit} more"


def _how(f: Mapping[str, Any]) -> str:
    if f.get("kind") == "json":
        n = len(f["values"])
        return f"{n} value{'s' if n != 1 else ''}"
    if f.get("kind") == "binary":
        return (f"differs (binary: {f['bytes'][A]} and {f['bytes'][B]} "
                f"bytes)")
    return f"{f['lines'][A]} line(s) out, {f['lines'][B]} in"


def _value_rows(differ: Sequence[Mapping[str, Any]], details: bool,
                la: str, lb: str) -> Tuple[List[List[str]], List[str]]:
    """(the rows of the values table, the lines under it: with
    `details`, each value the table had to cut, whole)."""
    from taxjson.lib import out as _out
    body: List[List[str]] = []
    whole: List[str] = []
    for f in differ:
        if f.get("kind") != "json":
            continue
        vals = f["values"]
        shown = vals if details else vals[:VALUES_SHOWN]
        for v in shown:
            ta, tb, cut = _cells(v)
            body.append([f["file"], path_text(v["path"]), ta, tb, _change(v)])
            if cut and details:
                whole.append(f"{f['file']}  {path_text(v['path'])}")
                for who, key in ((la, A), (lb, B)):
                    if key in v:
                        whole += _out.wrap(f"{who}: {_text(v[key])}", None,
                                           "  ", "    ")
        if len(vals) > len(shown):
            body.append([f["file"], f"+{len(vals) - len(shown)} more", "",
                         "", ""])
    return body, whole


def _diff_lines(f: Mapping[str, Any]) -> List[str]:
    lines = str(f["diff"]).rstrip("\n").split("\n")
    if len(lines) <= DIFF_LINES:
        return lines
    return lines[:DIFF_LINES] + [
        f"(the diff of {f['file']} is cut at {DIFF_LINES} lines: "
        f"{len(lines) - DIFF_LINES} more; --json has all of it)"]


def _label(s: Mapping[str, Any]) -> str:
    return (s["name"] if s["name"] == f"v{s['version']}"
            else f"{s['name']} (taxjson {s['version']})")


def _scope(doc: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """What was compared and what was not, for every result: the counts
    by area, what of work/ was left out by kind, and the one line on
    what no run writes."""
    areas, left = doc["areas"], doc["left_out"]
    said = ", ".join(f"{areas[x]} in {x}/" for x in AREAS)
    out = [("Compared", f"what `tjs run` wrote, offline, on a copy of this "
                        f"project: {said}")]
    if left:
        out.append(("Left out", ", ".join(
            f"{n} {k[:-1] if n == 1 and k.endswith('s') else k}"
            for k, n in left.items())
            + " (no result: tjs compare-versions -h)"))
    out.append(("Not compared", NOT_COMPARED))
    return out


def _again(doc: Mapping[str, Any], option: str) -> str:
    return f"tjs {COMMAND} {doc[A]['name']} {doc[B]['name']} {option}"


def _act_lines(doc: Mapping[str, Any]) -> List[str]:
    """The `! ` lines of a result, each one short line: a copy not
    checked against its tag, two installs of one version, a run that
    printed errors and ended with exit 0, input files both runs wrote
    alike, a run that wrote its private HOME."""
    from taxjson.lib import out as _out
    lines = [_out.act(f"{s['name']} was not checked against its tag (git "
                      f"could not read its checkout)", "tjs versions")
             for s in (doc[A], doc[B]) if not s["checked"]]
    if doc["same_version"]:
        lines.append(_out.act(
            f"{doc[A]['name']} and {doc[B]['name']} are both taxjson "
            f"{doc[A]['version']}: two installs of one version",
            "tjs versions"))
    for s in (doc[A], doc[B]):
        if s["errors"]:
            lines.append(_out.act(
                f"{s['name']}'s run ended with exit 0 after "
                f"{len(s['errors'])} error line(s)", _again(doc, "--keep")))
    same = [w["file"] for w in doc["inputs"]["same"]]
    if same:
        lines.append(_out.act(
            f"Both runs wrote {len(same)} of the copy's input files alike "
            f"({_names(same, 1)}); yours are untouched",
            _again(doc, "--details")))
    for s in (doc[A], doc[B]):
        if s["home_written"]:
            lines.append(_out.act(
                f"{s['name']}'s run wrote {_names(s['home_written'], 1)} "
                f"in its private HOME; yours is untouched"))
    # (a line longer than the width wraps, its later lines indented)
    return [part for ln in lines for part in _out.wrap(ln, None, "", "  ")]


def _error_pairs(doc: Mapping[str, Any], details: bool
                 ) -> List[Tuple[str, str]]:
    """The error lines of a run that ended with exit 0, whole: the first
    (and how many more), or with `details` every one."""
    out = []
    for s in (doc[A], doc[B]):
        errs = s["errors"]
        if not errs:
            continue
        more = len(errs) - 1
        out.append((f"Errors ({s['name']})", "\n".join(errs) if details
                    else errs[0] + (f" (+{more} more: --details)"
                                    if more else "")))
    return out


def _message_lines(doc: Mapping[str, Any], details: bool) -> List[str]:
    """The warnings and errors only one run printed, under their
    heading: each whole, wrapped."""
    from taxjson.lib import out as _out
    lines: List[str] = []
    for key, which in (("only_a", A), ("only_b", B)):
        only = doc["messages"][key]
        shown = only if details else only[:MESSAGES_SHOWN]
        for ln in shown:
            lines += _out.wrap(f"{doc[which]['name']}: {ln}", None, "", "  ")
        if len(only) > len(shown):
            lines.append(f"{doc[which]['name']}: +{len(only) - len(shown)} "
                         f"more (--details)")
    return ["", "MESSAGES ONLY ONE RUN PRINTED", *lines] if lines else []


def _input_lines(doc: Mapping[str, Any], details: bool) -> List[str]:
    """The files of the copy outside work/, reports/ and the exports
    that the two runs did not write alike, under their heading; with
    `details` the ones both wrote alike too."""
    from taxjson.lib import out as _out
    la, lb = doc[A]["name"], doc[B]["name"]
    rows = [[w["file"], w[A] or "-", w[B] or "-",
             "the two differ" if w["contents_differ"] else ""]
            for w in doc["inputs"]["differ"]]
    if details:
        rows += [[w["file"], w["change"], w["change"], "alike"]
                 for w in doc["inputs"]["same"]]
    if not rows:
        return []
    return ["", "INPUT FILES A RUN WROTE",
            *_out.fit_table(["FILE", la, lb, "RESULT"], rows,
                            aligns=["<", "<", "<", "<"])]


def _verdict(doc: Mapping[str, Any]) -> Tuple[int, str]:
    """(the files that differ: those both wrote differently and those
    only one wrote; what else differs and what the runs reported, for
    the verdict line)."""
    counts = doc["counts"]
    n = counts["differ"] + counts["only-a"] + counts["only-b"]
    also = []
    if doc["messages"]["only_a"] or doc["messages"]["only_b"]:
        also.append("the runs' warnings differ")
    if doc["inputs"]["differ"]:
        also.append("the runs wrote different input files")
    erred = [s["name"] for s in (doc[A], doc[B]) if s["errors"]]
    if erred:
        also.append(f"{' and '.join(erred)}: the run reported errors")
    return n, (f" ({'; '.join(also)})" if also else "")


def render(doc: Mapping[str, Any], *, details: bool = False) -> List[str]:
    """The text of a comparison that was made (`compared`): the verdict
    in one line, then what was compared and what was not (`_scope`);
    when something differs, per area (reports, work, exports) the files
    that differ, then the values that moved (FILE, VALUE, each
    version's, CHANGE), the warnings only one run printed, the input
    files the runs did not write alike, what only one version wrote,
    and with `details` every value, the long ones whole, and each text
    file's diff."""
    from taxjson.lib import out as _out
    la, lb = doc[A]["name"], doc[B]["name"]
    both = f"{_label(doc[A])} and {_label(doc[B])}"
    files, counts = doc["files"], doc["counts"]
    n, also = _verdict(doc)
    if not doc["different"]:
        return [*_out.wrap(f"No differences: {both} wrote the same "
                           f"{counts['identical']} files{also}."),
                *_out.kv_lines(_scope(doc) + _error_pairs(doc, details)),
                *_act_lines(doc), *_input_lines(doc, details)]
    differ = [f for f in files if f["status"] == "differ"]
    lines = _out.wrap(f"VERSIONS COMPARED — {both}: {n} of {len(files)} "
                      f"files differ{also}")
    lines += _out.kv_lines(_scope(doc))
    for area in AREAS:
        rows = [[f["file"], _how(f)] for f in differ
                if f["file"].startswith(area + "/")]
        if rows:
            lines += ["", AREA_HEADINGS[area]]
            lines += _out.fit_table(["FILE", "DIFFERS"], rows,
                                    aligns=["<", "<"])
    body, whole = _value_rows(differ, details, la, lb)
    if body:
        lines += ["", "VALUES"]
        lines += _out.fit_table(["FILE", "VALUE", la, lb, "CHANGE"], body,
                                aligns=["<", "<", ">", ">", ">"])
        if whole:
            lines += ["", *whole]
    lines += _message_lines(doc, details)
    lines += _input_lines(doc, details)
    lines.append("")
    one = counts["only-a"] + counts["only-b"]
    kv = [("Differ", f"{n} of {len(files)} files"
           + (f" ({one} written by one version only)" if one else ""))]
    for key, who in (("only-a", la), ("only-b", lb)):
        only = [f["file"] for f in files if f["status"] == key]
        if only:
            kv.append((f"Only {who}", _names(only, 1000 if details else 6)))
    kv.append(("Identical", f"{counts['identical']} files"))
    lines += _out.kv_lines(kv + _error_pairs(doc, details))
    lines += _act_lines(doc)
    if details:
        for f in differ:
            if f.get("kind") == "text":
                lines.append("")
                lines += _diff_lines(f)
    else:
        lines.append(_out.details_hint(
            _again(doc, "--details"), "every value, the files' diffs"))
    return lines


def failure(doc: Mapping[str, Any]) -> Tuple[str, List[str]]:
    """(headline, detail lines) of a comparison a failed run stopped."""
    f = doc["failed"]
    who = _label(doc[f["side"]])
    other = doc[B if f["side"] == A else A]["name"]
    details = list(f["errors"])
    details.append(
        f"{other} was not run." if doc["not_run"] else
        f"{other} ran; its result alone is no comparison and is not "
        f"shown.")
    details.append(
        f"The run's whole output: {doc['kept']}/{f['side']}/run.out"
        if doc["kept"] else
        f"The copy was removed. The run's whole output: tjs {COMMAND} "
        f"{doc[A]['name']} {doc[B]['name']} --keep")
    return f"{who}: {f['why']} on the copy: nothing was compared", details
