"""A synthetic HOME for every test process: no developer files, no network.

The suite used to pass on the maintainer's machine and fail on every
GitHub runner: `tjs run` reads its exchange rates from
~/.currency_price_cache.json, and the maintainer's real cache (filled by
years of online runs) answered every date a test project needed, while
a fresh runner had no cache, no [fx] extra and a live Bank of Canada
call. A test now never sees the developer's HOME:

  * HOME (and XDG_CACHE_HOME / XDG_CONFIG_HOME / XDG_DATA_HOME, and
    USERPROFILE on Windows) point at a private folder made for this
    process and removed when it exits; a `taxjson` subprocess a test
    starts inherits it.
  * That folder holds a SYNTHETIC rate cache (rate_cache below): one
    constant made-up rate per currency pair, every weekday from
    2000-01-01 to a week past today, recorded as the Bank of Canada /
    Yahoo coverage taxjson-to-base-curr reads. No rate in it is real.
  * TZ is one zone (ZONE), whatever the machine's or the caller's: a GitHub
    runner is on UTC, which taxjson does not take for a person's own zone,
    so a project with a crypto account passed on the maintainer's machine
    and was refused there (TJ-6407). A test of another zone, or of none,
    sets TZ or patches `system_timezone` itself.
  * TAXJSON_WIDTH=0 unless set (full messages, as the gate runs them).
  * TAXJSON_OFFLINE=1, so no stage downloads anything: rates, prices
    and crypto prices come from the caches only. A test of an online
    path injects its fetcher (or clears the variable itself).

`python -m unittest discover -s tests` imports this package before any
test module (discovery imports the packages it finds, in sorted order,
and `_hermetic` sorts first), so the switch is made before a test module
imports taxjson (lib/rate_cache and lib/crypto_prices read HOME at
import, and `CacheHome` runs that under this HOME whatever HOME the
environment holds: TJ-3889). The helpers that build projects (_style,
_qa_project, tax_rules), _planted_rates and the shared helpers' package
(_support) import it too, and a test module that imports lib/rate_cache
or lib/crypto_prices (or taxjson.bin's cache fillers, which load them)
imports it before them: a module run alone (`python -m unittest test_x`)
that loads one of those gets it first (test_test_layout checks it:
TJ-3857). A module that imports none of these runs alone with the HOME
it was given (TJ-3858): run one module as `python -m unittest _hermetic
test_x`, as the parallel runner does. Idempotent: a process that already
has one (TAXJSON_TEST_HOME, inherited from the test that started it)
keeps it. The setup imports nothing of taxjson.
"""
import atexit
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import time

MARK = "TAXJSON_TEST_HOME"
ZONE = "America/Toronto"

# Synthetic constant rates (made up; units of the second currency per
# unit of the first). The Bank of Canada pairs are the ones a CAD base
# reads, the Yahoo pairs the ones a USD base reads (and a CAD base
# before the Bank's series starts).
SYNTHETIC_RATES = {
    "USDCAD": "1.3500", "EURCAD": "1.5000", "GBPCAD": "1.7000",
    "CADUSD": "0.7407", "EURUSD": "1.1100", "GBPUSD": "1.2600",
}
# The sets a HOME can be made with (`home_env`). fx4: four places that
# do not end in zeros, so a converted figure carries six places and the
# gains file's 4-place cut can make a half cent that the engine's value
# is not (tests/_views_ab.py, step 6h). SYNTHETIC_RATES's two places
# never can.
RATE_SETS = {
    "default": SYNTHETIC_RATES,
    "fx4": {"USDCAD": "1.3457", "EURCAD": "1.4983", "GBPCAD": "1.7123",
            "CADUSD": "0.7431", "EURUSD": "1.1087", "GBPUSD": "1.2641"},
}
BOC_START = "2017-01-03"       # lib/rate_cache.BOC_START
NOON = ("2007-05-01", "2017-02-28")   # lib/rate_cache NOON_START, the day before NOON_BEFORE
FIRST = "2000-01-01"           # to_base_curr.DEFAULT_START


def _weekdays(lo: datetime.date, hi: datetime.date):
    d = lo
    while d <= hi:
        if d.weekday() < 5:
            yield d.isoformat()
        d += datetime.timedelta(days=1)


def rate_cache(today=None, rates=None) -> dict:
    """The synthetic ~/.currency_price_cache.json: every pair of `rates`
    (SYNTHETIC_RATES by default) on every weekday FIRST..today+7, as
    observations the cache's coverage says were asked for. CAD targets:
    Bank of Canada rows from BOC_START, its noon rows over NOON (as every
    online run caches them), Yahoo rows before; other targets: Yahoo rows
    throughout."""
    rates = SYNTHETIC_RATES if rates is None else rates
    today = today or datetime.date.today()
    lo = datetime.date.fromisoformat(FIRST)
    hi = today + datetime.timedelta(days=7)
    boc_lo = datetime.date.fromisoformat(BOC_START)
    cache = {"_coverage": {}, "_boc": {}, "_boc_noon": {}}
    for pair, rate in rates.items():
        if pair.endswith("CAD"):
            cache["_boc"][pair] = {"obs": {d: rate for d in
                                           _weekdays(boc_lo, hi)}}
            cache["_coverage"][f"boc:{pair}"] = [[BOC_START, hi.isoformat()]]
            cache["_boc_noon"][pair] = {"obs": {d: rate for d in _weekdays(
                *(datetime.date.fromisoformat(x) for x in NOON))}}
            cache["_coverage"][f"boc_noon:{pair}"] = [list(NOON)]
            y_hi = boc_lo - datetime.timedelta(days=1)
        else:
            y_hi = hi
        for d in _weekdays(lo, y_hi):
            cache[f"{pair}-{d}"] = float(rate)
        cache["_coverage"][f"yahoo:{pair}"] = [[FIRST, y_hi.isoformat()]]
    return cache


def home_env(home: str, rates: str = "default") -> dict:
    """Make `home` a synthetic HOME whose rate cache holds the set `rates`
    (RATE_SETS): the environment entries that point a process at it."""
    if rates not in RATE_SETS:
        raise ValueError(f"rates {rates!r}: one of {', '.join(RATE_SETS)}")
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, ".currency_price_cache.json"), "w",
              encoding="utf-8") as f:
        json.dump(rate_cache(rates=RATE_SETS[rates]), f)
    env = home_vars(home)
    for k in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        os.makedirs(env[k], exist_ok=True)
    return env


def home_vars(home: str) -> dict:
    """The environment entries that point a process at the synthetic HOME
    `home` (made by `home_env`), writing nothing: HOME, the XDG folders
    below it, MARK."""
    env = {"HOME": home, MARK: home,
           "XDG_CACHE_HOME": os.path.join(home, ".cache"),
           "XDG_CONFIG_HOME": os.path.join(home, ".config"),
           "XDG_DATA_HOME": os.path.join(home, ".local", "share")}
    if os.name == "nt":
        env["USERPROFILE"] = home
    return env


def environ(**extra: str) -> dict:
    """The environment as the setup left it (`ENVIRON`), with EXTRA set:
    the base of a subprocess environment a helper builds at its import.
    Not `os.environ` there: a test that sets a variable and is the first
    to import the helper would leave it in every later run (TJ-3951)."""
    return dict(ENVIRON, **extra)


def install() -> str:
    """Point this process (and every subprocess it starts) at a private
    synthetic HOME, offline. Returns the folder."""
    home = os.environ.get(MARK)
    if home and os.path.isdir(home) and os.environ.get("HOME") == home:
        return home
    os.environ["TZ"] = ZONE
    if hasattr(time, "tzset"):          # not on Windows
        time.tzset()
    home = tempfile.mkdtemp(prefix="taxjson-home-")
    atexit.register(shutil.rmtree, home, True)
    os.environ.update(home_env(home))
    os.environ["TAXJSON_OFFLINE"] = "1"
    # Unwrapped, full-length messages, as scripts/ci.sh runs the suite:
    # a GitHub runner sets no TAXJSON_WIDTH, and at a terminal width the
    # essentials-first output cuts long messages to one line. A test of
    # the cut view sets its own width (tests/_style.CapturedWidth).
    os.environ.setdefault("TAXJSON_WIDTH", "0")
    os.environ[MARK] = home
    return home


class _UnderHome:
    """Another loader, whose module code runs with the environment pointing
    at the synthetic HOME `home`. Each key is then put back unless it no
    longer holds what this import set (another thread's import of the
    other cache, or the test, changed it since: TJ-3915). The swap is the
    process's: a thread that reads HOME while the module code runs sees the
    synthetic one."""

    def __init__(self, loader, home: str):
        self._loader, self._home = loader, home

    def __getattr__(self, name):        # get_source, get_resource_reader, ...
        if name.startswith("__") or name in ("_loader", "_home"):
            raise AttributeError(name)  # a copy or pickle (TJ-3917)
        return getattr(self._loader, name)

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        env = home_vars(self._home)
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            self._loader.exec_module(module)
        finally:
            for k, v in saved.items():
                if os.environ.get(k) != env[k]:
                    continue
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class CacheHome:
    """The product's two caches name their file from HOME at import
    (lib/rate_cache, lib/crypto_prices: `CACHE_FILE`). This finder runs
    their module code under the setup's HOME, whatever HOME the environment
    holds by then, so a test that patches HOME and is the first to
    import one cannot leave it naming the test's own folder for the tests
    after it (TJ-3889). It imports nothing itself: taxjson still comes from
    the path a test module put first (TJ-3891). Every import of the two
    names in this process is served so, a reload too: a test of how
    `CACHE_FILE` follows HOME runs a process without this setup. A patch
    of `os.path.expanduser` itself is not covered. The names are the
    product modules that read HOME at import (tests/test_test_layout.py
    checks them: TJ-3916)."""

    NAMES = ("taxjson.lib.rate_cache", "taxjson.lib.crypto_prices")

    def __init__(self, home: str):
        self.home = home

    def find_spec(self, name, path=None, target=None):
        if name not in self.NAMES:
            return None
        for finder in sys.meta_path:
            find = getattr(finder, "find_spec", None)
            if finder is self or find is None:
                continue
            spec = find(name, path, target)
            if spec is not None:
                break
        else:
            return None
        if spec.loader is not None and hasattr(spec.loader, "exec_module"):
            spec.loader = _UnderHome(spec.loader, self.home)
        return spec


# --- A child that runs taxjson outside the tree under test (backlog TJ-5899) --
# Every process a test starts that runs taxjson's Python (this interpreter
# with `-m taxjson...`, `-c` code naming taxjson or a script importing it, or
# the venv's `tjs` / `taxjson-*` scripts) imports the taxjson this process
# imports, the tree under test: a child given an environment of its own lost
# the PYTHONPATH the suite runs with and imported the dev venv's editable
# install, a developer's own checkout (tests/_support/filing_checklist_cli.py
# `_cli`, in the gate's fresh clone too). An audit hook (`subprocess.Popen`)
# works out which taxjson each such child imports, as Python does: its
# script's folder or its working folder (no -P / -I), its PYTHONPATH (no -I /
# -E), else this interpreter's own install (probed once); a child elsewhere
# is refused before it starts. A child whose code or script puts its own
# entry on sys.path decides it itself (test_engine_layout asserts it); a
# test that runs another tree on purpose says so in the child's environment
# (OTHER_TREE). TAXJSON_TEST_CHILD_LOG=<file> appends one line per launch:
# its verdict (`judge_child`, or "writes bytecode") and its program.
#
# A child that imports taxjson here, this tree ("checked") or the one its
# code puts on sys.path ("own path": test_engine_layout's is this tree, under
# -I), writes no bytecode into it when this process's own environment keeps
# its bytecode out of the tree (`keeps_bytecode_out`, as the process started:
# NO_BYTECODE, a builder's run; or PYCACHE_PREFIX, a folder outside the one
# that holds the tree, the gate's and CI's, scripts/run_tests_parallel.py
# `bytecode_env`, TJ-5960): the child's environment does too, or its command
# line has -B (with -I or -E, which ignore the environment, -B alone). A child
# given an environment of its own without it wrote `__pycache__` folders into
# src/, and a scan of the tests' source missed shapes (backlog TJ-5922): such
# a child is refused before it starts (`child_writes_bytecode`).
OTHER_TREE = "TAXJSON_TEST_OTHER_TREE"
NO_BYTECODE = "PYTHONDONTWRITEBYTECODE"
PYCACHE_PREFIX = "PYTHONPYCACHEPREFIX"
# Code that imports taxjson (its text, `-c` or a script's).
_IMPORTS_TAXJSON = re.compile(r"\b(?:import|from)\s+taxjson\b"
                              r"|\b(?:import_module|run_module)\(\s*['\"]taxjson\b")
CHILD_LOG = "TAXJSON_TEST_CHILD_LOG"
_GUARD = {"tree": None, "site": None, "probed": False, "probing": False, "no_bytecode": False}


def _package_in(folder: str):
    """The real path of `folder`/taxjson when it is a package, else None."""
    pkg = os.path.join(folder or os.curdir, "taxjson")
    return os.path.realpath(pkg) if os.path.isfile(os.path.join(pkg, "__init__.py")) else None


def _site_package():
    """The taxjson this interpreter imports with no PYTHONPATH and no
    working folder (`-I`): its own install's, or None."""
    if not _GUARD["probed"]:
        import subprocess
        _GUARD["probing"] = True
        try:
            r = subprocess.run(
                [sys.executable, "-I", "-B", "-c", "import importlib.util as u; s = u.find_spec("
                 "'taxjson'); print(list(s.submodule_search_locations)[0] if s else '')"],
                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
                env={"PATH": os.environ.get("PATH", "")})
        finally:
            _GUARD["probing"] = False
        out = r.stdout.strip()
        _GUARD["site"], _GUARD["probed"] = (os.path.realpath(out) if out else None), True
    return _GUARD["site"]


def _python_run(args: list):
    """(isolated, ignores_env, path0, what, no_bytecode) of a `python ARGS`
    command line: whether -I / -E drop PYTHONPATH (and every PYTHON*
    variable), sys.path[0] as Python sets it (a script's folder, the working
    folder "", or None for -P / -I), what it runs: ("module", name), ("code",
    text), ("script", path) or None, and whether -B turns bytecode off."""
    isolated = ignores_env = safe = no_bytecode = False
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-m", "-c") and i + 1 < len(args):
            path0 = None if (safe or isolated) else ""
            return (isolated, ignores_env, path0, ("module" if a == "-m" else "code", args[i + 1]),
                    no_bytecode)
        if a.startswith("-c") and len(a) > 2:
            return (isolated, ignores_env, None if (safe or isolated) else "", ("code", a[2:]),
                    no_bytecode)
        if a in ("-X", "-W") and i + 1 < len(args):
            i += 2
            continue
        if a.startswith("-") and a != "-":
            isolated = isolated or "I" in a[1:]
            ignores_env = ignores_env or "E" in a[1:] or "I" in a[1:]
            safe = safe or "P" in a[1:]
            no_bytecode = no_bytecode or "B" in a[1:]
            i += 1
            continue
        path0 = None if (safe or isolated) else os.path.dirname(os.path.abspath(a))
        return isolated, ignores_env, path0, ("script", a), no_bytecode
    return isolated, ignores_env, None, None, no_bytecode


def _environment(env) -> dict:
    """A child's environment: `env` decoded, or this process's (None)."""
    return os.environ if env is None else {os.fsdecode(k): os.fsdecode(v) for k, v in env.items()}


def _program(executable, argv: list, envd) -> str:
    """The path of the program a child of this command line runs, a bare
    name looked up on the child's PATH."""
    prog = os.fsdecode(executable) if executable else argv[0]
    if os.sep not in prog:
        prog = shutil.which(prog, path=envd.get("PATH")) or prog
    return os.path.abspath(prog)


def judge_child(executable, argv, cwd, env):
    """(verdict, why) of a child of this command line: "not taxjson" (not
    taxjson's Python), "other tree" (OTHER_TREE in its environment, or no
    tree here), "own path" (its code or script sets sys.path), "checked"
    (it imports this process's taxjson) or "refused", `why` saying where it
    imports taxjson from instead."""
    if isinstance(argv, (str, bytes)) or not argv:
        return "not taxjson", ""
    argv = [os.fsdecode(a) for a in argv]
    envd = _environment(env)
    prog = _program(executable, argv, envd)
    name = os.path.basename(prog)
    if os.path.dirname(prog) != os.path.dirname(os.path.abspath(sys.executable)):
        return "not taxjson", ""
    if name in ("tjs", "taxjson") or name.startswith("taxjson-"):
        ignores_env, path0 = False, None
    elif name.startswith("python"):
        _isolated, ignores_env, path0, what, _no_bytecode = _python_run(argv[1:])
        if what is None or (what[0] == "module" and not what[1].startswith("taxjson")):
            return "not taxjson", ""
        if what[0] in ("code", "script"):
            text = what[1]
            if what[0] == "script":
                try:
                    with open(text, encoding="utf-8") as f:
                        text = f.read()
                except (OSError, ValueError):
                    return "not taxjson", ""
            if not _IMPORTS_TAXJSON.search(text):
                return "not taxjson", ""
            if "sys.path" in text:
                return "own path", ""
    else:
        return "not taxjson", ""
    if OTHER_TREE in envd or _GUARD["tree"] is None:
        return "other tree", ""
    folders = [] if path0 is None else [path0 or (os.fsdecode(cwd) if cwd else os.getcwd())]
    if not ignores_env:
        folders += [p for p in envd.get("PYTHONPATH", "").split(os.pathsep) if p]
    pkg = next((p for p in (_package_in(f) for f in folders) if p), None)
    where = "its PYTHONPATH or its folder"
    if pkg is None:
        pkg, where = _site_package(), "this interpreter's own install (no PYTHONPATH reaches a tree)"
    if pkg == _GUARD["tree"]:
        return "checked", ""
    return "refused", (f"{' '.join(argv)[:160]}: it imports taxjson from {pkg or 'nowhere'} "
                       f"({where}), not the tree under test, {_GUARD['tree']}: give it the tree "
                       f"(tests/_support/suite_child_env `child_env`, or PYTHONPATH)")


def child_imports_elsewhere(executable, argv, cwd, env):
    """Why a child of this command line imports another taxjson than this
    process's, or "" (judge_child)."""
    return judge_child(executable, argv, cwd, env)[1]


def keeps_bytecode_out(envd, cwd=None) -> bool:
    """Whether a Python with the environment `envd` (started in `cwd`)
    writes no bytecode into the tree under test: NO_BYTECODE set, or
    PYCACHE_PREFIX a folder outside the one that holds the tree (a relative
    one read from `cwd`), where every cache goes instead (TJ-5960)."""
    if envd.get(NO_BYTECODE):
        return True
    prefix = envd.get(PYCACHE_PREFIX)
    if not prefix:
        return False
    where = os.path.realpath(os.path.join(os.fsdecode(cwd) if cwd else os.getcwd(), prefix))
    top = os.path.dirname(_GUARD["tree"]) if _GUARD["tree"] else None
    return top is None or not (where == top or where.startswith(top + os.sep))


def child_writes_bytecode(executable, argv, env, verdict="checked", cwd=None):
    """Why a child of this command line, one that imports this process's
    taxjson (judge_child's `verdict` "checked") or the taxjson its code puts
    on sys.path ("own path"), would write its bytecode into that tree while
    this process's own environment keeps its bytecode out of it
    (`keeps_bytecode_out`, as the process started), or "": neither its
    environment (when its command has no -I or -E; started in `cwd`) nor its
    command line (-B) keeps it out too (TJ-5922, TJ-5960)."""
    if not _GUARD["no_bytecode"] or isinstance(argv, (str, bytes)) or not argv:
        return ""
    argv = [os.fsdecode(a) for a in argv]
    envd = _environment(env)
    ignores_env = no_bytecode = False
    if os.path.basename(_program(executable, argv, envd)).startswith("python"):
        _isolated, ignores_env, _path0, _what, no_bytecode = _python_run(argv[1:])
    if no_bytecode or (not ignores_env and keeps_bytecode_out(envd, cwd)):
        return ""
    what = (f"it imports the tree under test, {_GUARD['tree']}," if verdict == "checked" else
            f"its code puts its own entry on sys.path (the tree under test, {_GUARD['tree']}, "
            f"or another: which, cannot be told) and imports taxjson")
    head = (f"{' '.join(argv)[:160]}: {what} with bytecode on, where this process keeps its "
            f"own out of the tree ({NO_BYTECODE}, or {PYCACHE_PREFIX} outside it) ")
    if keeps_bytecode_out(envd, cwd):
        return head + "(its -I or -E ignores the variable in its environment): add -B to its command"
    return head + (f"(its environment does neither, its command has no -B): give it the variable "
                   f"(tests/_support/suite_child_env `child_env`, or {NO_BYTECODE}=1 in its env)")


def _child_guard(event, args):
    if event != "subprocess.Popen" or _GUARD["probing"]:
        return
    executable, argv, cwd, env = args
    verdict, why = judge_child(executable, argv, cwd, env)
    bytecode = (child_writes_bytecode(executable, argv, env, verdict, cwd)
                if verdict in ("checked", "own path") else "")
    if bytecode:
        verdict = "writes bytecode"
    log = os.environ.get(CHILD_LOG)
    if log:
        try:
            with open(log, "a", encoding="utf-8") as f:
                prog = argv if isinstance(argv, (str, bytes)) else (argv[:1] or [""])[0]
                f.write(f"{verdict}\t{os.fsdecode(prog)}\n")
        except OSError:
            pass
    if why:
        raise RuntimeError(f"tests/_hermetic: a child that runs another taxjson: {why} "
                           f"(backlog TJ-5899)")
    if bytecode:
        raise RuntimeError(f"tests/_hermetic: a child that writes bytecode into the tree: {bytecode} "
                           f"(backlog TJ-5922)")


def install_child_guard() -> None:
    """The audit hook, once per process (a second copy of this module adds
    none: the mark is on sys): the tree is the taxjson this process
    imports, found without importing it (none: nothing to hold); whether
    this process's environment keeps its bytecode out of the tree, as it
    started (`keeps_bytecode_out`)."""
    if getattr(sys, "_taxjson_test_child_guard", False):
        return
    import importlib.util
    spec = importlib.util.find_spec("taxjson")
    locs = list(spec.submodule_search_locations or []) if spec is not None else []
    _GUARD["tree"] = os.path.realpath(locs[0]) if locs else None
    _GUARD["no_bytecode"] = keeps_bytecode_out(os.environ)
    sys._taxjson_test_child_guard = True
    sys.addaudithook(_child_guard)


# The folder, kept here: a test may patch the environment, record and all.
HOME = install()
# The environment as the setup leaves it (`environ`).
ENVIRON = dict(os.environ)
# One finder, with the newest setup's HOME (a second copy of this module,
# imported without the record, made a new one: TJ-3920).
for _finder in sys.meta_path:
    if type(_finder).__name__ == "CacheHome":
        _finder.home = HOME
        break
else:
    sys.meta_path.insert(0, CacheHome(HOME))
# One audit hook: a child that runs another taxjson stops (TJ-5899).
install_child_guard()
