"""Several taxjson releases installed as copies, one of them the default,
switched for a shell or for one command (`tjs install`, `tjs versions`,
`tjs use`, `tjs default`, `tjs upgrade`, `tjs uninstall`, and the
TAXJSON_VERSION override the launcher reads).

The model (docs/upgrading.md, Switching versions):

- a copy is a complete install of exactly one release in its own folder,
  `<versions folder>/vX.Y.Z` (~/.local/share/taxjson-versions, or
  TAXJSON_VERSIONS_DIR): its own clone at that tag, its own virtualenv
  from that tag's own locks. install.sh builds it (`--add`), the one this
  taxjson runs from, through `<versions folder>/.repo`, a bare mirror of
  the remote (the one the mirror was made from; the first time
  TAXJSON_REPO, else this taxjson's own checkout's `origin`);
- the default is the version the file `<versions folder>/default` names
  (`tjs default vX.Y.Z`: install.sh `--default`; `tjs upgrade`:
  install.sh with no mode option, which builds the channel's release as
  a copy first), run by the launcher scripts `tjs` and `taxjson` in
  ~/.local/bin; the manager, the file
  `<versions folder>/manager`, is who runs the version commands for
  every copy: a version (a copy whose release says MANAGER_API) or the
  path of a tjs outside the versions folder;
- the copy is pinned: its folder holds the marker `.taxjson-pinned`
  (lib/channels PINNED_MARKER) naming the version, written last. A folder
  without it is not an installed copy, whatever it holds;
- everything here works from outside the copy: an old release knows
  nothing of markers, the versions folder or switching, and needs to;
- a copy is run through its `bin/` folder, which the installer writes:
  POSIX shims `tjs`, `taxjson` and one per taxjson-* tool. A shim runs
  the sibling copy a TAXJSON_VERSION names (or refuses), hands the
  version commands (MANAGER_CMDS) to the manager, marked so that it runs
  that one command alone (handed_over), and runs the copy's venv/bin
  program otherwise, with TAXJSON_DEV_DIR naming a file so the release's
  own deploy refuses. The copy's venv/bin is never put on PATH;
- `tjs use vX.Y.Z` cannot change the shell that started it: `use --init`
  prints a shell function, which evals what `use --emit` prints when its
  first line is USE_SENTINEL (PATH with the copy's bin/ first, the one
  entry an earlier `use` added removed, TAXJSON_USE naming the version
  and TAXJSON_USE_PATH that entry);
- `TAXJSON_VERSION=vX.Y.Z tjs ...`: the launcher (cli/main) re-executes
  that copy's tjs with the same arguments before it reads anything, and
  each taxjson-* console script does the same (bin/_entry). A version
  that is not installed stops it: it never runs another version in its
  place.

A machine installed before the copies (one checkout with its venv in
~/.local/share/taxjson, linked into ~/.local/bin) has no default set
until `tjs upgrade` converts it (install.sh, "An older install"): `tjs
versions` shows what `tjs` on PATH is, and names that folder
(old_install).
"""

import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import (Any, Callable, Dict, Iterator, List, Mapping, Optional,
                    Sequence, Tuple)

from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT
from taxjson.lib import channels as ch
from taxjson.lib import safe_write as sw

VERSIONS_DIR_ENV = "TAXJSON_VERSIONS_DIR"
# One command on another version (the launcher's override).
OVERRIDE_ENV = "TAXJSON_VERSION"
# What `tjs use` set in this shell: the version's name (vX.Y.Z or dev),
# and the PATH entry it put first (removed by the next `use`).
USE_ENV = "TAXJSON_USE"
USE_PATH_ENV = "TAXJSON_USE_PATH"
DEV = "dev"
DEFAULT = "default"
# A copy's shim folder (install.sh write_shims); the build lock beside
# the copies (sbs_lock).
SHIMS = "bin"
# The versions folder's layout this taxjson knows, and that it has the
# version commands for it: install.sh reads this very line in a copy's
# source (knows_layout) before it makes that copy the manager.
MANAGER_API = 2
# The versions folder's own files (install.sh: "The default and the
# manager"): the default's version; the manager (a version, or the path
# of a tjs); the layout's number; where the launchers are; the mirror.
DEFAULT_FILE = "default"
REMOTE_TAGS = "taxjson-remote-tags"
MANAGER_PTR = "manager"
LAYOUT_FILE = ".layout"
LAUNCHERS_FILE = ".launchers"
MIRROR = ".repo"
REPOSITORY_FILE = ".repository"
# What marks the launcher script and a copy's shim (install.sh
# LAUNCH_SIGN, SHIM_SIGN).
LAUNCH_SIGN = "taxjson launcher of the default copy"
SHIM_SIGN = "taxjson side-by-side shim"
COPY = "copy"
# The first line of what `use --emit` prints: the shell function evals
# nothing else (a help page, an old release's output are shown as text).
USE_SENTINEL = "# taxjson-use: switch code for the shell function to eval"
# The first line of what an explicit `use --emit` prints, for the person's
# own eval: never USE_SENTINEL, so through the function it is shown as
# text (and the eval around it gets it).
EMIT_HEADER = "# taxjson: switch code for this shell (tjs use --emit); eval it"
# Set by the shell function for the `tjs use ...` it runs: a plain
# `use VERSION` then prints the switch code instead of refusing.
FUNCTION_ENV = "TAXJSON_USE_FUNCTION"
# Set by a copy's shim on the command line it hands to the manager: the
# version of the copy in use (handed_over).
SHIM_FROM_ENV = "TAXJSON_SHIM_FROM"
# The commands that manage the versions: they run in the taxjson that was
# started, whatever TAXJSON_VERSION says.
# (as a copy's shim lists them, install.sh)
MANAGER_CMDS = ("install", "versions", "use", "default", "upgrade",
                "uninstall", "channels", "promote", "compare-versions")
# The shells `use --init` writes a function for (one POSIX text).
SHELLS = ("bash", "zsh")
PROFILES = {"bash": "~/.bashrc", "zsh": "~/.zshrc"}
# What the installer must not inherit from the shell that runs
# `tjs install` or `tjs default`: the folder of an older install, the
# launchers' folder, a channel and a dry run, and the version override.
# `tjs upgrade` keeps the first two (_UPGRADE_KEEPS): where an older
# install is looked for, and where the launchers go.
_INSTALLER_SCRUB = ("TAXJSON_DIR", "TAXJSON_BIN", "TAXJSON_CHANNEL",
                    "TAXJSON_DRY_RUN", "TAXJSON_REMEMBER_CHANNEL",
                    "TAXJSON_MANAGER", "TAXJSON_RESOLVED_FILE",
                    OVERRIDE_ENV)
_UPGRADE_KEEPS = ("TAXJSON_DIR", "TAXJSON_BIN")


class VersionsError(ValueError):
    """A refusal: its headline, the detail lines (the fix), and the exit
    code (2: a usage or input error; 1: an install or removal that
    failed)."""

    def __init__(self, text: str, *details: str, code: int = EXIT_INPUT):
        super().__init__(text)
        self.text = text
        self.details = tuple(details)
        self.code = code


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def first_kind(argv: Sequence[str]) -> str:
    """Whose line a `tjs` command line is, by its FIRST command word, as
    a copy's shim decides it (install.sh shim_text: the same rule, the
    same words): `manager` when that word is a version command
    (MANAGER_CMDS), else `copy`. Before it only the global options that
    take a folder are stepped over, in the spellings the parser takes:
    -C DIR, -CDIR, --dir DIR, --dir=DIR and --dir's abbreviations --di,
    --d. Anything else in first place (-h, --version, `--`, an empty
    argument, another command, an unknown word) makes the line the
    copy's: a line that cannot be told with certainty is not a version
    command, and no later word is looked at (but after compare-versions,
    whose operands the shim counts). The copy's own parser is
    where a version command later in a line is stopped (pinned_may_run)."""
    skip = False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("-C", "--dir", "--di", "--d"):
            skip = True
            continue
        if (len(a) > 2 and a.startswith("-C")) or a.startswith(
                ("--dir=", "--di=", "--d=")):
            continue
        return "manager" if a in MANAGER_CMDS else "copy"
    return "copy"


def running_pinned() -> Optional[str]:
    """The release this taxjson is a pinned copy of: the marker
    PINNED_MARKER beside its own source tree (`<copy>/src/taxjson`),
    whatever the environment says and whether or not the folder is still
    a git checkout (a copy whose .git is gone is a copy). None: a
    development checkout, the old layout's install, a wheel.

    A marker that is a link: the shim, the launcher, install.sh and
    `copy_state` take it for no marker (the copy is not run through
    them, not listed as installed); here its text is read through the
    link, so a taxjson started by its path beside one is still held to
    the copy's rule."""
    try:
        root = Path(ch.__file__).resolve().parents[3]
        text = (root / ch.PINNED_MARKER).read_text(
            encoding="utf-8", errors="replace")[:64].strip()
    except (OSError, IndexError):
        return None
    return text if ch.TAG_RE.match(text) else None


def pinned_may_run(tag: str, cmd: str, alone: bool,
                   env: Optional[Mapping[str, str]] = None) -> None:
    """A version command (`cmd`) on a command line parsed by a taxjson
    that is the pinned copy of `tag`: refused, wherever it stands on the
    line, unless it is alone on it (`alone`: the one command the parser
    found) and this copy runs it as the manager: a shim handed it over
    (TAXJSON_SHIM_FROM), or this copy is the manager recorded, or no
    manager that works is recorded (typed to this copy by its path, the
    line the shim names then: its `install` records one again).

    The invariant this holds: a copy is a release tag; no release up to
    v3.3.0 has a version command; every release that has them has this
    check, so no line makes a copy run `uninstall` or `default` for
    itself. (The code without it, between v3.3.0 and the first release
    with these commands, was never a release.)"""
    env = _env(env)
    if not alone:
        raise VersionsError(
            f"`{cmd}` is a version command, and it is not alone on this "
            f"line (this is the copy of {tag})",
            f"A version command ({', '.join(MANAGER_CMDS)}) runs alone, "
            f"in the manager: run it apart.", "Nothing was run.")
    if env.get(SHIM_FROM_ENV):
        return
    mgr = manager(env)
    if mgr["version"] == tag or mgr["state"] != "ok":
        return
    raise VersionsError(
        f"`{cmd}` is a version command: the manager runs it "
        f"({mgr['path']}), not this copy of {tag}",
        f"Type it as `tjs {cmd} ...`, alone on its line: the launcher and "
        f"every copy's shim hand it on.", "Nothing was run.")


def posix_only(what: str) -> None:
    """Side-by-side versions are for Linux and macOS (install.sh is a
    bash script; `use` writes a POSIX shell function)."""
    if os.name == "nt":
        raise VersionsError(
            f"{what} is not supported on Windows",
            "Side-by-side versions need the bash installer and a POSIX "
            "shell: Linux, macOS or WSL.")


# ------------------------------------------------------------ the folder
def versions_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Where the side-by-side copies live: TAXJSON_VERSIONS_DIR, else
    ~/.local/share/taxjson-versions. Never inside the production copy's
    checkout."""
    env = _env(env)
    d = env.get(VERSIONS_DIR_ENV)
    if not d:
        home = Path(env["HOME"]) if env.get("HOME") else Path.home()
        return home / ".local" / "share" / "taxjson-versions"
    p = Path(d).expanduser()
    if not p.is_absolute():
        raise VersionsError(
            f"{VERSIONS_DIR_ENV}={d} is not an absolute path",
            "A relative folder would name another place from each "
            "folder a command runs in.")
    return p


def _pointer(name: str, env: Optional[Mapping[str, str]] = None
             ) -> Optional[str]:
    """The text of `<versions folder>/<name>` (a regular file, never a
    link): None with no file; "" for a file in any shape but exactly one
    line and its newline, with no control character and no space at
    either end (damaged: read as not set, by install.sh `pointer` and
    the shim's and the launcher's `line_of` too: one rule, lib/channels
    `one_line`)."""
    return ch.one_line(versions_dir(env) / name)


def layout_check(env: Optional[Mapping[str, str]] = None) -> None:
    """A versions folder a newer taxjson laid out is not read or written
    by this one."""
    said = _pointer(LAYOUT_FILE, env)
    if said is None:
        return
    if not said.isdigit() or int(said) > MANAGER_API:
        raise VersionsError(
            f"{versions_dir(env)} is in a layout this taxjson does not "
            f"know ({LAYOUT_FILE} says {said!r}; this one knows "
            f"{MANAGER_API})",
            "A newer taxjson made it: run the version commands with that "
            "one.", "Nothing was done.")


def default_tag(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The version the default file names (vX.Y.Z), or None: no file, or
    one that names no version."""
    said = _pointer(DEFAULT_FILE, env)
    return said if said and ch.TAG_RE.match(said) else None


def launcher_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Where the launchers `tjs` and `taxjson` are: where install.sh
    --default put them (LAUNCHERS_FILE), else ~/.local/bin."""
    env = _env(env)
    said = _pointer(LAUNCHERS_FILE, env)
    if said and os.path.isabs(said):
        return Path(said)
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    return home / ".local" / "bin"


def _signed(exe: Path, sign: str) -> bool:
    """`exe` is a script of the installer's: a regular file (no link)
    whose first lines carry `sign`."""
    try:
        if exe.is_symlink() or not exe.is_file():
            return False
        with exe.open("rb") as f:
            return sign.encode() in f.read(600)
    except OSError:
        return False


def _carries(exe: Path, sign: str) -> bool:
    """`exe`, a link followed, is a file that carries `sign` anywhere
    (what a shim's and install.sh mgr_path_ok's `grep` of a manager sees,
    the whole file read)."""
    want = sign.encode()
    try:
        with exe.open("rb") as f:
            tail = b""
            for chunk in iter(lambda: f.read(1 << 16), b""):
                if want in tail + chunk:
                    return True
                tail = chunk[-len(want):]
    except OSError:
        return False
    return False


def is_launcher(exe: Optional[Path]) -> bool:
    return exe is not None and _signed(exe, LAUNCH_SIGN)


# (ASCII digits and spaces, as sed's [0-9] and [[:space:]] read them)
_API_RE = re.compile(r"^MANAGER_API = ([0-9]+)\s*$", re.M | re.ASCII)


def knows_layout(folder: Path) -> bool:
    """A copy's release has the version commands for this layout (its
    own MANAGER_API line, the first, as install.sh api_known and the
    shim's api_ok read it)."""
    try:
        # (bytes, no newline translation: a line ends at \n alone, as
        # for sed)
        text = (folder / "src" / "taxjson" / "lib" / "versions.py"
                ).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return False
    m = _API_RE.search(text)
    return bool(m) and int(m.group(1)) >= MANAGER_API


def manager(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Who runs the version commands for every copy: {version (a copy's),
    path (the program), dir, state}: `ok`; `unset` (none recorded);
    `missing` (the copy or program named is gone, or is none a shim may
    hand a command to)."""
    env = _env(env)
    said = _pointer(MANAGER_PTR, env)
    out: Dict[str, Any] = {"version": None, "path": None, "dir": None,
                           "state": "unset", "problem": None}
    if not said:
        return out
    out["state"] = "missing"
    if ch.TAG_RE.match(said):
        folder = copy_dir(said, env)
        exe = bin_dir(folder) / "tjs"
        out.update(version=said, dir=str(folder), path=str(exe))
        out["problem"] = _manager_problem(folder, said, recorded=True)
        if out["problem"] is None:
            out["state"] = "ok"
        return out
    out["path"] = said
    exe = Path(said)
    try:
        inside = versions_dir(env).resolve() in exe.resolve().parents
    except OSError:
        inside = True
    # (a link to a shim or to the launcher is one: a shim would hand the
    # command to itself)
    if (exe.is_absolute() and not inside and exe.is_file()
            and os.access(exe, os.X_OK) and not _carries(exe, SHIM_SIGN)
            and not _carries(exe, LAUNCH_SIGN)):
        out["state"] = "ok"
    else:
        out["problem"] = ("the program is gone, or is a copy's shim or "
                          "the launcher")
    return out


def launcher_versions_dir(exe: Path) -> Optional[Path]:
    """The versions folder a launcher script belongs to (its `versions=`
    line, as install.sh launcher_text quotes it), or None."""
    try:
        text = exe.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return None
    m = re.search(r"^versions='(.*)'$", text, re.M)
    return Path(m.group(1).replace("'\\''", "'")) if m else None


# The 0.2 s waits `_lock_try` made for a holder with no name yet: counted
# among the tries, so the wait is what the refusal states.
_LOCK_SLEPT = [0]
# A process id as a holder's line names it: no sign, no leading zero, ASCII
# digits (install.sh lock_try, the launcher).
_PID_RE = re.compile(r"[1-9][0-9]*\Z", re.ASCII)


def _holder(lock: Path) -> str:
    """The text of a lock folder's pid file, its newlines at the end off,
    as install.sh lock_try and the launcher read it (`$(cat ...)`): the
    "PID START" of the run that holds it, compared exactly; "" for none."""
    try:
        return (lock / "pid").read_bytes().decode(
            "utf-8", errors="surrogateescape").rstrip("\n")
    except OSError:
        return ""


def _live_pid(holder: str) -> Optional[int]:
    """The process id a lock's holder text names, when that very process
    lives (`_proc_id` says exactly that text); None otherwise."""
    pid = holder.split(" ", 1)[0]
    if _PID_RE.match(pid) and _proc_id(int(pid)) == holder:
        return int(pid)
    return None


def _lock_try(lock: Path, me: str) -> Optional[int]:
    """Take the lock folder for `me` ("PID START"), as install.sh
    lock_try does: None when taken (new, or a dead holder's taken over);
    else the live holder's process id (0: another run is taking a dead
    holder's lock over, or took it first)."""
    try:
        lock.mkdir()
    except FileExistsError:
        pass
    except OSError as e:
        # No lock folder and none can be made: nobody holds it.
        raise VersionsError(
            f"the lock folder {lock} cannot be made ({e.strerror or e})",
            "Nothing was done. Nothing else is running: make its folder "
            "writable and run this again.", code=EXIT_FAILURE) from None
    else:
        with sw.open_new(lock / "pid") as f:    # (a new file: the folder
            f.write(me + "\n")                  # was made a moment ago)
        return None
    holder = ""
    for _ in range(10):         # a holder that has not written its name yet
        holder = _holder(lock)
        if holder:
            break
        time.sleep(0.2)
        _LOCK_SLEPT[0] += 1
    pid = _live_pid(holder)
    if pid is not None:
        return pid
    try:
        (lock / "takeover").mkdir()
    except OSError:
        return 0
    if _holder(lock) != holder:
        with contextlib.suppress(OSError):
            (lock / "takeover").rmdir()
        return 0
    sw.write_atomic(lock / "pid", me + "\n", suffix=f".{os.getpid()}")
    (lock / "takeover").rmdir()
    return None


@contextlib.contextmanager
def state_locked(env: Optional[Mapping[str, str]] = None) -> Iterator[None]:
    """The versions folder's short lock (install.sh state_lock: the same
    folder and protocol), held while a copy is removed or the manager
    moved: a live holder is waited for (TAXJSON_STATE_WAIT tries, 0.2 s
    apart; 300: a minute), then refused, exit 2, nothing done."""
    env = _env(env)
    lock = versions_dir(env) / ".state.lock"
    me = _proc_id(os.getpid())
    if me is None:
        raise VersionsError(
            "this needs a ps with `-o lstart=` (procps on Linux, the BSD "
            "ps of macOS): it tells a running install from one that died",
            "Nothing was done.")
    said = env.get("TAXJSON_STATE_WAIT") or "300"
    if not said.isdigit():
        raise VersionsError(
            f"TAXJSON_STATE_WAIT={said} is not a number of tries (0.2 s "
            f"apart; 300 unless set)", "Nothing was done.")
    tries = int(said)
    n = 0
    while True:
        _LOCK_SLEPT[0] = 0
        holder = _lock_try(lock, me)
        if holder is None:
            break
        n += 1 + _LOCK_SLEPT[0]
        if n >= tries:
            raise VersionsError(
                "another install or change of the default is running"
                + (f" (process {holder})" if holder else ""),
                f"Nothing was done. If none is running, remove the lock "
                f"folder: {lock}")
        time.sleep(0.2)
    try:
        yield
    finally:
        if _holder(lock) == me:
            with contextlib.suppress(OSError):
                (lock / "pid").unlink()
            with contextlib.suppress(OSError):
                lock.rmdir()


def mirror_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    return versions_dir(env) / MIRROR


def known_channels(env: Optional[Mapping[str, str]] = None
                   ) -> Tuple[Dict[str, Any], Optional[str]]:
    """Where the channels pointed when this machine last read the remote
    (the mirror, never the network): ({stable, beta, latest, read_at,
    source}, a problem or None). Everything None without a mirror."""
    out: Dict[str, Any] = {"stable": None, "beta": None, "latest": None,
                           "read_at": None, "source": None}
    mirror = mirror_dir(env)
    if mirror.is_symlink() or not mirror.is_dir():
        return out, None
    out["source"] = (_git_mirror(mirror, "config", "--get",
                                 "remote.origin.url") or "").strip() or None
    # The last good reading (install.sh mirror_read, REMOTE_TAGS): its
    # day, and the tags the remote had then: `latest` is the newest of
    # them, never a tag it withdrew (the mirror keeps those too). No
    # such file: the remote was never read into this mirror.
    try:
        lines = (mirror / REMOTE_TAGS).read_text(
            encoding="utf-8").splitlines()
    except OSError:
        return out, None
    if not lines or not re.fullmatch(r"read \d{4}-\d\d-\d\d", lines[0]):
        return out, (f"{mirror / REMOTE_TAGS} is damaged: the channels "
                     f"are not shown (the next install reads them again)")
    out["read_at"] = lines[0].split()[1]
    tags = ch.release_tags(lines[1:])
    out["latest"] = tags[0] if tags else None
    out["_tags"] = tags
    # (the branch by its full name, which must be there: never a tag
    # named like it)
    text = None
    if _git_mirror(mirror, "show-ref", "--verify", "--quiet",
                   "refs/heads/main") is not None:
        text = _git_mirror(mirror, "show",
                           f"refs/heads/main:{ch.CHANNELS_FILE}")
    if text is None:
        return out, None
    try:
        named = ch.parse_channels(text, f"{ch.CHANNELS_FILE} on main")
    except ch.ChannelsError as e:
        return out, f"{e} (as last read: {mirror})"
    out.update({k: named.get(k) for k in ch.NAMED})
    return out, None


def tag_of(text: Optional[str]) -> Optional[str]:
    """`vX.Y.Z` from `vX.Y.Z` or `X.Y.Z`; None for anything else (a path,
    a channel name)."""
    t = (text or "").strip()
    if t[:1].isdigit():
        t = "v" + t
    return t if ch.TAG_RE.match(t) else None


def copy_dir(tag: str, env: Optional[Mapping[str, str]] = None) -> Path:
    return versions_dir(env) / tag


def _marker(folder: Path, name: str) -> Optional[str]:
    """A marker file's one line (a regular file, never a link): None with
    no file; "" for one in any other shape (lib/channels one_line: the
    rule install.sh copy_installed and the shim's is_copy read it by)."""
    return ch.one_line(folder / name)


def bin_dir(folder: Path) -> Path:
    """A checkout's virtualenv programs (the development checkout's PATH
    entry; a copy's is `shim_dir`)."""
    return folder / "venv" / "bin"


def shim_dir(folder: Path) -> Path:
    """A side-by-side copy's PATH entry: the shims the installer wrote."""
    return folder / SHIMS


def lock_dir(tag: str, env: Optional[Mapping[str, str]] = None) -> Path:
    """The installer's build lock of `tag` (install.sh sbs_lock)."""
    return versions_dir(env) / f".{tag}.lock"


def _proc_id(pid: int) -> Optional[str]:
    """`PID START` of a live process, as install.sh proc_id writes it (the
    start time `ps` gives: a reused process id is another identity; ps
    answers for another user's process too), or None when it is gone."""
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                           capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL,
                           # (C and UTC: one text from every shell,
                           # whatever its language and time zone)
                           env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    start = " ".join(r.stdout.split())
    return f"{pid} {start}" if start else None


def lock_holder(tag: str, env: Optional[Mapping[str, str]] = None
                ) -> Optional[int]:
    """The process id of a build of `tag` that is running: the lock's pid
    file names a process (`PID START`) and that very process lives, by
    the rule the installer applies. None for no lock, or a dead (or
    reused-id) holder's."""
    return _live_pid(_holder(lock_dir(tag, env)))


def _lock_text(tag: str, env: Optional[Mapping[str, str]]) -> str:
    """What a refusal says of a held lock: the folder to remove when no
    install runs (never a process to stop: the id may be reused)."""
    return (f"Wait for it, then `tjs versions`. If no install of {tag} is "
            f"running, remove the lock folder: {lock_dir(tag, env)}")


def _exe_in(bindir: Path) -> Optional[Path]:
    """The launcher in a bin folder: `tjs`, or `taxjson` (a release from
    before the short name)."""
    for name in ("tjs", "taxjson"):
        p = bindir / name
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def copy_state(folder: Path, tag: str) -> Tuple[str, str]:
    """(state, why) of `<versions folder>/<tag>`: `installed` (the pinned
    marker names the tag and the launcher is there), `incomplete` (a
    build that did not finish, or a marked copy with no launcher),
    `broken` (marked as installed, its program or its shims gone),
    `foreign` (not a copy `tjs install` made) or `absent`."""
    if folder.is_symlink():
        return "foreign", "a symbolic link, not a folder"
    if not folder.is_dir():
        return ("foreign", "a file, not a folder") if folder.exists() \
            else ("absent", "")
    pinned = _marker(folder, ch.PINNED_MARKER)
    if pinned == tag:
        if _exe_in(bin_dir(folder)) is None:
            return "broken", ("marked as installed, but venv/bin/tjs "
                              "is gone")
        if _exe_in(shim_dir(folder)) is None:
            # Never run through venv/bin in its place: the shims are what
            # keep an old release to its own version and commands.
            return "broken", ("no bin/ shim folder (made by hand or "
                              "by an earlier build)")
        return "installed", ""
    if pinned:
        return "foreign", (f"its {ch.PINNED_MARKER} names {pinned}, "
                           f"not {tag}")
    if pinned is not None:
        if copy_checkout(folder, tag) == "at-tag":
            # This release's copy, its marker damaged: `tjs install`
            # builds it again in place (install.sh add_copy), as a copy
            # whose program is gone.
            return "broken", (f"its {ch.PINNED_MARKER} is not one line "
                              f"naming {tag} (its checkout is at the tag)")
        return "foreign", (f"its {ch.PINNED_MARKER} is not one line "
                           f"naming {tag}")
    if (_marker(folder, ch.BUILDING_MARKER) is not None
            or (folder.parent / f".{tag}.lock" / "building").is_file()):
        # (the lock's `building`: a build stopped before its marker)
        return "incomplete", "a build that did not finish"
    return "foreign", (f"no {ch.PINNED_MARKER} marker: not a copy "
                       f"`tjs install` made")


def _fix(tag: str, state: str, why: str,
         env: Optional[Mapping[str, str]] = None) -> str:
    """The commands that mend a copy that is not `installed`: each one
    works from that state (a broken copy that is the default cannot be
    uninstalled: another release is made the default first)."""
    if state == "absent":
        return f"tjs install {tag}"
    if state == "incomplete":
        return f"tjs install {tag}"
    if state == "broken":
        # (the same release tag: `tjs install` removes what is left and
        # builds it again in place, also when it is the default or the
        # manager)
        return f"tjs install {tag} builds it again in place"
    return "move the folder aside"


def copies(env: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Every `vX.Y.Z` entry of the versions folder, newest first."""
    root = versions_dir(env)
    try:
        names = [p.name for p in root.iterdir()]
    except OSError:
        names = []
    rows = []
    for tag in ch.release_tags(names):
        state, why = copy_state(root / tag, tag)
        if state != "installed" and lock_holder(tag, env) is not None:
            state, why = "installing", (f"being installed (process "
                                        f"{lock_holder(tag, env)})")
        rows.append({"version": tag, "dir": str(root / tag), "state": state,
                     "problem": why or None,
                     "checkout": copy_checkout(root / tag, tag)
                     if state == "installed" else None,
                     "built": built_with(root / tag)})
    return rows


# The file in a copy that says how it was built (install.sh BUILT_FILE).
BUILT_FILE = ".taxjson-built"


def built_with(folder: Path) -> Optional[Dict[str, Any]]:
    """How that copy was built, as the installer recorded it: {extras
    (a list), fetch (True: the plugin is in, False: left out, None: the
    release has no separate plugin), python, python_version}; None for a
    copy built before this was recorded."""
    path = folder / BUILT_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    said = dict(line.split("=", 1) for line in text.splitlines()
                if "=" in line)
    return {"extras": [e for e in said.get("extras", "").split(",") if e],
            "fetch": {"1": True, "0": False}.get(said.get("fetch", "")),
            "python": said.get("python") or None,
            "python_version": said.get("python_version") or None}


def built_said(built: Optional[Mapping[str, Any]]) -> str:
    """A copy's build options in a few words."""
    if built is None:
        return "not recorded"
    return "; ".join(x for x in (
        "extras " + (",".join(built["extras"]) or "none"),
        {True: "fetch plugin in", False: "no fetch plugin"}.get(
            built["fetch"], ""),
        built["python_version"] or "") if x)


# Where the caller's environment points git (tjs run from a git hook):
# removed for the looks at an install's own checkout.
# What names a repository, a work tree, an index, an object store or a
# namespace (install.sh clears the same names at its top: of git's own
# `git rev-parse --local-env-vars`, and from git(1) the last three).
# Not the user's configuration given in the environment
# (GIT_CONFIG_COUNT, GIT_CONFIG_KEY_n, GIT_CONFIG_VALUE_n,
# GIT_CONFIG_PARAMETERS): kept, as ~/.gitconfig is.
_GIT_ELSEWHERE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE",
                  "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                  "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR",
                  "GIT_PREFIX", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE",
                  "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE",
                  "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES",
                  "GIT_QUARANTINE_PATH")


def _git_mirror(mirror: Path, *args: str) -> Optional[str]:
    """A read-only git look at the bare mirror, named with --git-dir (a
    `safe.bareRepository=explicit` refuses a bare repository found by
    its folder): its output, or None."""
    return _git_here(mirror, *args, how="--git-dir")


def _git_here(repo: Path, *args: str, how: str = "-C") -> Optional[str]:
    """A read-only git look at `repo` itself (lib/channels `_git`'s
    options), whatever GIT_DIR and the like say: its output, or None."""
    env = {k: v for k, v in os.environ.items() if k not in _GIT_ELSEWHERE}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    where = [f"--git-dir={repo}"] if how == "--git-dir" else ["-C", str(repo)]
    try:
        # (a byte that does not decode is U+FFFD, never a crash: TJ-5726)
        r = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c",
             "core.hooksPath=/dev/null", *where, *args],
            capture_output=True, text=True, errors="replace",
            stdin=subprocess.DEVNULL, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def copy_checkout(folder: Path, tag: str) -> str:
    """Is the copy's checkout the release it is marked as: `at-tag`,
    `moved` (HEAD is not at the tag, or the checkout has no such tag),
    `modified` (a tracked file differs) or `unknown` (no git checkout, or
    git did not answer): install.sh git_state, the shim's state_of. Three
    git calls at most (two rev-parse, one status)."""
    if not ch.is_checkout(folder):
        return "unknown"
    g = _git_here
    head = g(folder, "rev-parse", "HEAD")
    if head is None:
        return "unknown"
    # (git reads the checkout: without its tag, it is not at its tag)
    want = g(folder, "rev-parse", f"refs/tags/{tag}^{{commit}}")
    if want is None or head.strip() != want.strip():
        return "moved"
    st = g(folder, "status", "--porcelain", "--untracked-files=no")
    if st is None:
        return "unknown"
    return "modified" if st.strip() else "at-tag"


_CHECKOUT_SAID = {
    "moved": "its checkout is not at the tag: not the release it is "
             "marked as",
    "modified": "tracked files of its checkout are modified: not the "
                "release as published",
    "unknown": "its checkout could not be read (git): not checked "
               "against the tag",
}


# ------------------------------------------------------------------ PATH

def path_entries(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """PATH's entries as they are (an empty one kept; none for an empty
    PATH): joined again they are PATH, byte for byte."""
    path = _env(env).get("PATH", "")
    return path.split(os.pathsep) if path else []


def clean_path(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """PATH's entries without the ONE entry a `use` added: the first
    that is exactly TAXJSON_USE_PATH. Nothing else is removed (an entry
    of the user's own that names the same folder stays), so `use X` then
    `use` gives PATH back byte for byte."""
    env = _env(env)
    out = path_entries(env)
    used = env.get(USE_PATH_ENV, "")
    if used and used in out:
        out.remove(used)                # the first occurrence only
    return out


def _which(entries: Sequence[str]) -> Optional[Path]:
    """The first `tjs` (else `taxjson`) in these PATH entries, as the
    shell finds it (a link is not followed). An empty entry (the current
    folder) is skipped."""
    for name in ("tjs", "taxjson"):
        for e in entries:
            if not e:
                continue
            p = Path(e) / name
            if p.is_file() and os.access(p, os.X_OK):
                return p
    return None


# ----------------------------------------------------------- the installs
def _same(a: Optional[Path], b: Optional[Path]) -> bool:
    if a is None or b is None:
        return False
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _pinned_tag(root: Path, env: Mapping[str, str]) -> Optional[str]:
    """The version of the side-by-side copy `root` is, or None."""
    tag = _marker(root, ch.PINNED_MARKER)
    if tag and ch.TAG_RE.match(tag) and _same(root, copy_dir(tag, env)):
        return tag
    return None


def running_root() -> Optional[Path]:
    """The checkout this taxjson runs from (None: an installed wheel)."""
    try:
        return ch._package_checkout()
    except OSError:
        return None


def dev_dir(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """The development checkout `use dev` runs: TAXJSON_DEV_DIR, else the
    checkout this taxjson is an editable install of (not the production
    copy, not a pinned copy), else the default `tjs` when it is one."""
    env = _env(env)
    try:
        dev = ch.dev_checkout(env)
    except ch.ChannelsError as e:
        raise VersionsError(str(e)) from None
    if dev is not None:
        return dev
    d = install_of(_which(clean_path(env)), env)
    return Path(d["dir"]) if d["kind"] == "development checkout" else None


def _root_of(exe: Path) -> Optional[Path]:
    """The folder a launcher belongs to (a link to it followed):
    `<root>/venv/bin/tjs`, or a side-by-side copy's shim `<root>/bin/tjs`
    (the folder holding the pinned marker)."""
    try:
        real = exe.resolve()
    except OSError:
        return None
    if real.parent.name != "bin" or len(real.parents) < 2:
        return None
    if _marker(real.parents[1], ch.PINNED_MARKER) is not None:
        return real.parents[1]
    if len(real.parents) < 3 or real.parents[1].name != "venv":
        return None
    return real.parents[2]


def install_of(exe: Optional[Path], env: Optional[Mapping[str, str]] = None,
               *, git: bool = False) -> Dict[str, Any]:
    """What install a launcher belongs to: its folder, its kind (`copy`,
    `production copy`: the old layout's checkout, `development
    checkout`, `other`), the version of a copy and, with `git`, the
    release tag, commit and branch of a checkout. The launcher script
    (`launcher` true) is the default's copy; with no usable default its
    kind is `launcher` and it has no folder."""
    env = _env(env)
    out: Dict[str, Any] = {"path": str(exe) if exe else None, "dir": None,
                           "kind": None, "version": None, "release": None,
                           "commit": None, "branch": None,
                           "modified": None, "launcher": False,
                           "launcher_versions_dir": None}
    if exe is None:
        return out
    if is_launcher(exe):
        out.update(launcher=True, kind="launcher")
        theirs = launcher_versions_dir(exe)
        out["launcher_versions_dir"] = str(theirs) if theirs else None
        if theirs is not None and not _same(theirs, versions_dir(env)):
            return out                  # another versions folder's
        tag = default_tag(env)
        if tag and copy_state(copy_dir(tag, env), tag)[0] == "installed":
            out.update(dir=str(copy_dir(tag, env)), kind=COPY, version=tag,
                       release=tag)
        return out
    root = _root_of(exe)
    tag = _pinned_tag(root, env) if root is not None else None
    if root is not None and tag:
        out.update(dir=str(root), kind=COPY, version=tag, release=tag)
        return out
    if root is not None and _same(root, ch.prod_dir(env)):
        out["kind"] = "production copy"
    elif (root is not None and ch.is_checkout(root)
          and (root / "pyproject.toml").is_file()):
        out["kind"] = "development checkout"
    else:
        out["kind"] = "other"
        return out
    out["dir"] = str(root)
    if git:
        out.update(_checkout_at(root))
    return out


def _checkout_at(root: Path) -> Dict[str, Any]:
    """A checkout's release tag, commit and branch, and whether a tracked
    file is modified (each None when not read: no git checkout, a
    detached HEAD has no branch)."""
    out: Dict[str, Any] = {"release": None, "commit": None, "branch": None,
                           "modified": None}
    if not ch.is_checkout(root):
        return out
    g = _git_here
    out["release"] = (g(root, "describe", "--tags", "--exact-match")
                      or "").strip() or None
    out["commit"] = (g(root, "rev-parse", "--short", "HEAD")
                     or "").strip() or None
    out["branch"] = (g(root, "symbolic-ref", "--quiet", "--short",
                       "HEAD") or "").strip() or None
    st = g(root, "status", "--porcelain", "--untracked-files=no")
    out["modified"] = None if st is None else bool(st.strip())
    return out


def _name_of(inst: Mapping[str, Any], dev: Optional[Path]) -> Optional[str]:
    """How `tjs versions` names an install: a copy's version (the
    launcher is the default's copy), `dev`, or None (no tjs, or one that
    is neither: the old layout's checkout, another program)."""
    if inst["path"] is None:
        return None
    if inst["kind"] == COPY:
        return str(inst["version"])
    if dev is not None and inst["dir"] and _same(Path(inst["dir"]), dev):
        return DEV
    return None


def _remote_says(root: Path, tag: str) -> Optional[str]:
    """What the repository, as the mirror last fetched it (refs/staging:
    also a reading that was refused), says of an installed copy's
    release, one answer: `reissued` (its tag of that name is another
    commit than the copy's), `withdrawn` (it has no such tag),
    `unreleased` (the tag is there, on the same commit, and is no
    release now: not an annotated tag, or not on main's history), else
    `ok`. None: no mirror, or nothing was ever fetched into it."""
    mirror = root / MIRROR
    if mirror.is_symlink() or not mirror.is_dir():
        return None
    if _git_mirror(mirror, "rev-parse", "-q", "--verify",
                   "refs/staging/main") is None:
        return None
    ref = f"refs/staging/tags/{tag}"
    # (by its exact name: `rev-parse` of a name that is gone answers
    # for a tag that is named like it)
    theirs = ""
    if _git_mirror(mirror, "show-ref", "--verify", "--quiet", ref) is not None:
        theirs = (_git_mirror(mirror, "rev-parse", "-q", "--verify",
                              f"{ref}^{{commit}}") or "").strip()
    ours = (_git_here(root / tag, "rev-parse", "-q", "--verify",
                      f"refs/tags/{tag}^{{commit}}") or "").strip()
    if theirs and ours and theirs != ours:
        return "reissued"
    if not theirs:
        return "withdrawn"
    kind = (_git_mirror(mirror, "cat-file", "-t", ref) or "").strip()
    on_main = _git_mirror(mirror, "merge-base", "--is-ancestor", theirs,
                          "refs/staging/main") is not None
    return "ok" if kind == "tag" and on_main else "unreleased"


_REMOTE_SAID = {
    "reissued": "the repository's {v} is another commit than this copy's: "
                "a release is never moved, so nothing is installed from "
                "the repository while it differs (this copy is the release "
                "as it was installed)",
    "withdrawn": "the repository no longer has this release (as last "
                 "read): it was withdrawn; the copy stays installed, and "
                 "is not installed again",
    "unreleased": "the repository's {v} is no release any more (not an "
                  "annotated tag on the main branch's history): it is not "
                  "installed again; the copy stays installed",
}
_REMOTE_WORD = {"reissued": "tagged again elsewhere",
                "withdrawn": "withdrawn", "unreleased": "not a release now"}


def aside_folders(env: Optional[Mapping[str, str]] = None
                  ) -> List[Dict[str, str]]:
    """The folders a rebuild of a broken copy left in the versions folder
    (install.sh aside_done, the REBUILD branch): `kept` (`.kept-vX.Y.Z.N`:
    the old folder, kept because it held files that are not the
    release's: the user's to remove; nothing ever moves it) and
    `rebuild` (`.rebuild-vX.Y.Z`: what a rebuild that was stopped moved
    aside; the next `tjs install vX.Y.Z` deals with it). Each {dir,
    version, kind}."""
    root = versions_dir(env)
    try:
        names = sorted(p.name for p in root.iterdir())
    except OSError:
        return []
    out = []
    for name in names:
        if name.startswith(".kept-v"):
            kind, tag = "kept", name[len(".kept-"):].rsplit(".", 1)[0]
        elif name.startswith(".rebuild-v"):
            kind, tag = "rebuild", name[len(".rebuild-"):]
        else:
            continue
        folder = root / name
        if folder.is_dir() and not folder.is_symlink():
            out.append({"dir": str(folder), "version": tag, "kind": kind})
    return out


def aside_said(row: Mapping[str, str]) -> str:
    """One line for a folder `aside_folders` found."""
    if row["kind"] == "kept":
        return (f"{row['dir']} is a folder kept from a copy of "
                f"{row['version']} that was built again (it held files "
                f"that are not the release's): yours to look at and remove")
    return (f"{row['dir']} is what a rebuild of {row['version']} that was "
            f"stopped moved aside: tjs install {row['version']} deals "
            f"with it")


def old_install(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The folder of an install of the layout before the copies, when
    one is there (install.sh old_found reads the same things): a folder
    with a venv/ that is no copy (a git checkout, or what is left of
    one), at TAXJSON_DIR, else in the installer's own place,
    ~/.local/share/taxjson."""
    env = _env(env)
    named = (env.get("TAXJSON_DIR") or "").strip()
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    old = (Path(named) if os.path.isabs(named)
           else home / ".local" / "share" / "taxjson")
    try:
        if ((old / "venv").is_dir()
                and _marker(old, ch.PINNED_MARKER) is None
                and not (old / ch.BUILDING_MARKER).exists()
                and versions_dir(env) not in (old, *old.parents)):
            return str(old)
    except (OSError, VersionsError):
        pass
    return None


# How the older install's folder is removed, once nothing runs it.
OLD_REMOVE = "tjs uninstall --older-install"


def _rows_said(rows: List[Dict[str, Any]], in_use: Optional[str],
               dtag: Optional[str], mgr: Mapping[str, Any],
               chans: Mapping[str, Any], known: Optional[List[str]],
               root: Path, env: Mapping[str, str]) -> List[str]:
    """Each copy's row completed (what marks it on the page), and what
    is wrong with a copy, as `status` says it."""
    problems: List[str] = []
    for r in rows:
        # One answer of the repository a copy (`remote`), so one line
        # and one word; `withdrawn` and `reissued` are that answer as
        # two yes / no.
        r["remote"] = (_remote_says(root, r["version"])
                       if r["state"] == "installed" else None)
        r["withdrawn"] = (None if r["remote"] is None
                          else r["remote"] == "withdrawn")
        r["reissued"] = (None if r["remote"] is None
                         else r["remote"] == "reissued")
        r["in_use"] = in_use == r["version"]
        r["is_default"] = dtag == r["version"]
        r["is_manager"] = mgr["version"] == r["version"]
        # (a copy the repository does not have as that release now
        # carries no channel's mark)
        r["channels"] = [c for c in ch.CHANNELS if chans[c] == r["version"]
                         and r["remote"] in (None, "ok")]
        if r["state"] == "installing":
            continue                    # said on its line; nothing to fix
        if r["state"] != "installed":
            problems.append(f"{r['version']} is not usable ({r['problem']}): "
                            f"{_fix(r['version'], r['state'], r['problem'] or '', env)}")
        elif r["checkout"] != "at-tag":
            problems.append(f"{r['version']}: {_CHECKOUT_SAID[r['checkout']]}"
                            f" — tjs uninstall {r['version']}, then tjs "
                            f"install {r['version']}")
        if r["remote"] in _REMOTE_SAID:
            problems.append(f"{r['version']}: " + _REMOTE_SAID[
                r["remote"]].format(v=r["version"]))
    return problems


def _state_said(said: Optional[str], dtag: Optional[str],
                default: Mapping[str, Any], shell: Mapping[str, Any],
                shell_exe: Optional[Path], on_path: Optional[str],
                used: Optional[str], mgr: Mapping[str, Any],
                installed: bool, root: Path, env: Mapping[str, str]
                ) -> List[str]:
    """What is wrong with the versions folder's own state (the default's
    file, the launcher, this shell's tjs, the manager), as `status` says
    it."""
    problems: List[str] = []
    if said is not None and dtag is None:
        problems.append(f"{root / DEFAULT_FILE} is damaged (not one line "
                        f"naming a version): the default is not set; tjs "
                        f"default vX.Y.Z writes it again")
    if _pointer(MANAGER_PTR, env) == "":
        problems.append(f"{root / MANAGER_PTR} is damaged (not one line): "
                        f"no manager is recorded")
    if default["state"] == "missing":
        problems.append(
            f"the default is {dtag}, which is not installed "
            f"({default['dir']}): tjs default vX.Y.Z names another "
            f"release, tjs install {dtag} builds it again")
    elif default["state"] == "ok":
        launcher = launcher_dir(env) / "tjs"
        theirs = (launcher_versions_dir(launcher)
                  if is_launcher(launcher) else None)
        if not is_launcher(launcher):
            old = old_install(env)
            link = (os.path.realpath(launcher) if launcher.is_symlink()
                    else "")
            if old and link.startswith(os.path.realpath(old) + os.sep):
                problems.append(
                    f"the default is {dtag}, but {launcher} is still the "
                    f"link of the older install ({old}): `tjs` runs that "
                    f"one; tjs upgrade converts it")
            else:
                problems.append(
                    f"the default is {dtag}, but {launcher} is not its "
                    f"launcher: tjs default {dtag} writes it")
        elif theirs is not None and not _same(theirs, root):
            problems.append(
                f"the default here is {dtag}, but {launcher} is the "
                f"launcher of another versions folder ({theirs}): `tjs` "
                f"runs that folder's default, not this one's")
    foreign = (shell["launcher"] and shell["launcher_versions_dir"]
               and not _same(Path(shell["launcher_versions_dir"]), root))
    if shell_exe is None:
        problems.append("no `tjs` on PATH")
    elif foreign:
        problems.append(
            f"`tjs` on PATH ({shell_exe}) is the launcher of another "
            f"versions folder, {shell['launcher_versions_dir']}: this "
            f"shell runs that folder's default; this page is of {root}")
    elif on_path is None and dtag:
        if shell["launcher"]:
            # (the launcher, with a default it cannot run: the commands
            # named on this page are typed by this tjs's own path)
            mine = running_root()
            problems.append(
                f"`tjs` on PATH is the launcher ({shell_exe}), and the "
                f"default ({dtag}) cannot be run now: until it is mended, "
                f"type the commands of this page by this tjs's own path ("
                + (str(mine / 'venv' / 'bin' / 'tjs') if mine is not None
                   else "its venv/bin/tjs") + ")")
        else:
            problems.append(
                f"`tjs` on PATH is {shell_exe}, which is neither "
                f"the default's launcher, a copy's nor the "
                f"development checkout's: this shell does not run "
                f"the default ({dtag})")
    if used and used != on_path:
        problems.append(
            f"{USE_ENV} says {used}, but `tjs` on PATH is "
            f"{on_path or shell_exe or 'missing'}: run `tjs use {used}` "
            f"again, or `tjs use` for the default")
    if mgr["state"] == "missing":
        problems.append(
            f"the manager, {mgr['version'] or mgr['path']}, is gone or "
            f"cannot be handed a command ({root / MANAGER_PTR}): in a "
            f"shell that runs a copy the version commands stop; `tjs "
            f"install vX.Y.Z` (an installed release will do) with a tjs "
            f"that has them, by its path, records one again")
    elif mgr["state"] == "unset" and installed:
        problems.append(
            f"no manager is recorded ({root / MANAGER_PTR}): in a shell "
            f"that runs a copy the version commands stop; `tjs install "
            f"vX.Y.Z` (an installed release will do) records one")
    return problems


def status(env: Optional[Mapping[str, str]] = None,
           old_said: Optional[Callable[..., List[str]]] = None
           ) -> Dict[str, Any]:
    """Everything `tjs versions` shows, as data (its --json).
    `old_said`: lib/older_install versions_line, which words the lines
    about the older install's place (the command passes
    it; that module imports this one)."""
    env = _env(env)
    layout_check(env)
    root = versions_dir(env)
    shell_exe = _which(path_entries(env))
    shell = install_of(shell_exe, env)
    problems: List[str] = []
    try:
        dev = dev_dir(env)
    except VersionsError as e:
        dev = None
        problems.append(e.text)
    on_path = _name_of(shell, dev)
    used = env.get(USE_ENV) or None
    rows = copies(env)
    installed = {r["version"]: r for r in rows if r["state"] == "installed"}
    # What a command would really run: TAXJSON_VERSION, when it is set in
    # this shell, wins over PATH for every command but the version ones.
    want = (env.get(OVERRIDE_ENV) or "").strip() or None
    in_use = on_path
    if want:
        named = DEV if want == DEV else tag_of(want)
        if named == DEV:
            in_use = DEV if dev is not None else None
        elif named in installed:
            in_use = named
        else:
            in_use = None
        problems.append(override_note(env) or "")
    # The default: the version the default file names.
    said = _pointer(DEFAULT_FILE, env)
    dtag = default_tag(env)
    default: Dict[str, Any] = {"path": None, "dir": None, "kind": None,
                               "version": dtag, "release": dtag,
                               "commit": None, "branch": None,
                               "modified": None, "state": "unset",
                               "in_use": False}
    if dtag:
        folder = copy_dir(dtag, env)
        default.update(dir=str(folder), kind=COPY, state="missing")
        if any(r["version"] == dtag and r["state"] == "broken"
               for r in rows):
            default["state"] = "broken"     # (said on the copy's line)
        if dtag in installed:
            default.update(
                state="ok", path=str(shim_dir(folder) / "tjs"),
                in_use=in_use == dtag,
                modified={"at-tag": False, "modified": True}.get(
                    installed[dtag]["checkout"]))
    mgr = manager(env)
    chans, chan_problem = known_channels(env)
    # The releases the repository had when it was last read (None: never
    # read): an installed one it no longer has was withdrawn.
    known = chans.pop("_tags", None)
    problems += _rows_said(rows, in_use, dtag, mgr, chans, known, root, env)
    problems += _state_said(said, dtag, default, shell, shell_exe, on_path,
                            used, mgr, bool(installed), root, env)
    if chan_problem:
        problems.append(chan_problem)
    aside = aside_folders(env)
    problems += [aside_said(a) for a in aside]
    old = old_install(env)
    if old_said:
        problems += old_said(old, default["state"], env)
    elif old:
        problems.append(
            f"a folder with a venv/ is at the older install's place: {old}")
    dev_row = None
    if dev is not None:
        dev_row = {"dir": str(dev),
                   "usable": _exe_in(bin_dir(dev)) is not None,
                   **_checkout_at(dev),
                   "in_use": in_use == DEV,
                   "is_default": False}
    run_root = running_root()
    return {"versions_dir": str(root), "in_use": in_use, "use": used,
            "override": want,
            "default": default,
            "dev": dev_row,
            "running": {"dir": str(run_root) if run_root else None,
                        "version": ch.running_build()["version"]},
            "shell": {"path": shell["path"], "name": on_path,
                      "kind": shell["kind"], "dir": shell["dir"],
                      "launcher": shell["launcher"],
                      "launcher_versions_dir":
                          shell["launcher_versions_dir"]},
            "manager": mgr,
            "channel": ch.remembered_channel(),
            "channels": chans,
            "old_install": old,
            "aside": aside,
            "versions": rows, "problems": problems}


# Every state `default.state` can be (status), and the page's text for it
# ({v}: the version the default's file names).
DEFAULT_SAID = {
    "ok": "{v}",
    "unset": "none set (tjs default vX.Y.Z)",
    "missing": "{v}, not installed",
    "broken": "{v}, broken (tjs install {v} builds it again)",
}


def _on(inst: Mapping[str, Any]) -> str:
    """A checkout's release, or its branch and commit; `+ modified` when
    a tracked file differs (not the release as published)."""
    more = " + modified" if inst.get("modified") else ""
    if inst.get("release"):
        return str(inst["release"]) + more
    if inst.get("commit"):
        return (f"{inst['branch']} @ {inst['commit']}" if inst.get("branch")
                else f"{inst['commit']} (not a release)") + more
    return "(version not read)"


def render(st: Mapping[str, Any], width_: Optional[int] = None) -> str:
    """The text page of `tjs versions`, in the house layout: the default,
    the channels as last read, the development checkout and (when it is
    none of them) this shell's tjs as `label:  value` lines; the copies
    one a line, marked `default`, `←in use` (the one `tjs` runs in this
    shell) and with the channels that named them when last read;
    problems as items; the ways to switch last."""
    from taxjson.lib.out import Doc
    mark = "  ←in use"
    d = Doc(f"TAXJSON VERSIONS — in {st['versions_dir']}", width_=width_)
    d.blank()
    df = st["default"]
    pairs = [("default", DEFAULT_SAID[df["state"]].format(v=df["version"]))]
    cs = st["channels"]
    if st["channel"] or cs["read_at"]:
        known = ", ".join(f"{c} {cs[c]}" for c in ch.CHANNELS if cs[c])
        pairs.append(("channel", (st["channel"] or "none remembered") + (
            f"  ({known}; as read {cs['read_at']}, tjs channels reads now)"
            if known else "")))
    dev = st["dev"]
    if dev:
        pairs.append(("dev", f"{_on(dev)}  ({dev['dir']})"
                      + ("" if dev["usable"] else "  no venv/bin/tjs")
                      + (mark if dev["in_use"] else "")))
    sh = st["shell"]
    if sh["path"] and sh["name"] is None:
        pairs.append(("this shell", f"{sh['path']}  ({sh['kind']})"))
    d.kv(pairs, "  ")
    d.section("INSTALLED")
    rows = st["versions"]
    if not rows:
        d.para("(none — tjs install vX.Y.Z; tjs channels all lists the "
               "releases)", "  ")
    wide = max((len(r["version"]) for r in rows), default=0)
    apart = st["manager"]["version"] not in (None, df["version"])
    default_built = next((r["built"] for r in rows if r["is_default"]), None)
    for r in rows:
        if r["state"] == "installing":
            tail = "being installed"
        elif r["state"] != "installed":
            tail = r["state"]
        else:
            tail = "  ".join(x for x in (
                "" if r["checkout"] == "at-tag" else
                "not checked" if r["checkout"] == "unknown" else
                r["checkout"],
                _REMOTE_WORD.get(r["remote"], ""),
                "default" if r["is_default"] else "",
                "manager" if r["is_manager"] and apart else "",
                ("built: " + built_said(r["built"])
                 if (not r["is_default"] and default_built is not None
                     and r["built"] is not None
                     and {k: r["built"][k] for k in ("extras", "fetch",
                                                     "python")}
                     != {k: default_built[k] for k in ("extras", "fetch",
                                                       "python")}) else ""),
                mark.strip() if r["in_use"] else "",
                *(f"←{c}" for c in r["channels"])) if x)
        d.line(f"  {r['version']:<{wide}}  {tail}".rstrip())
    for p in st["problems"]:
        d.item(p, "", "! ")
    d.blank()
    d.para("Switch: tjs default vX.Y.Z (every shell), tjs use vX.Y.Z "
           "(this shell; tjs use alone: the default), or "
           "TAXJSON_VERSION=vX.Y.Z tjs ... (one command). One project "
           "copy per version.")
    return d.text()


# ------------------------------------------------------------------- use
def resolve(name: Optional[str], env: Optional[Mapping[str, str]] = None
            ) -> Tuple[Optional[str], Optional[Path]]:
    """(name, bin folder) of what `use NAME` or TAXJSON_VERSION=NAME
    runs: an installed side-by-side copy, or `dev`; (None, None) for no
    name (the default). Anything not installed is refused, naming
    `tjs install`: it is never installed here."""
    env = _env(env)
    if not (name or "").strip():
        return None, None
    name = str(name).strip()
    if name == DEV:
        dev = dev_dir(env)
        if dev is None:
            raise VersionsError(
                "no development checkout to use",
                "Set TAXJSON_DEV_DIR to it; `tjs versions` lists what is "
                "installed.")
        if _exe_in(bin_dir(dev)) is None:
            raise VersionsError(
                f"the development checkout {dev} has no venv/bin/tjs",
                "Set it up there: scripts/dev-setup.sh")
        return DEV, bin_dir(dev)
    tag = tag_of(name)
    if tag is None:
        raise VersionsError(
            f"{name!r} is not a version",
            "Give a release (vX.Y.Z), dev, or nothing for the default; "
            "`tjs versions` lists what is installed.")
    folder = copy_dir(tag, env)
    state, why = copy_state(folder, tag)
    if state != "installed" and lock_holder(tag, env) is not None:
        raise VersionsError(f"{tag} is not installed yet: it is being "
                            f"installed", _lock_text(tag, env))
    if state != "installed":
        raise VersionsError(
            f"{tag} is not installed" + (f" ({folder}: {why})" if why else ""),
            f"Install it first: {_fix(tag, state, why, env)}"
            if state in ("absent", "incomplete", "broken")
            else f"{folder} is in the way: move it aside, then tjs "
                 f"install {tag}")
    # A copy that is not its release any more is not run as it: the point
    # is known good versions. (`unknown`, git could not read it, runs:
    # `use` says so, `tjs versions` lists it.)
    checkout = copy_checkout(folder, tag)
    if checkout in ("modified", "moved"):
        raise VersionsError(
            f"{tag} is not run: {_CHECKOUT_SAID[checkout]} ({folder})",
            f"Build it again: tjs uninstall {tag}, then tjs install {tag}")
    return tag, shim_dir(folder)


def override_note(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """What `tjs versions` and `tjs use` say when TAXJSON_VERSION is set
    in the shell: a switch changes nothing while it is."""
    want = (_env(env).get(OVERRIDE_ENV) or "").strip()
    if not want:
        return None
    return (f"{OVERRIDE_ENV}={want} is set: every tjs command in this "
            f"shell runs that version until it is unset (a `tjs use` "
            f"changes nothing while it is)")


def unchecked_note(name: Optional[str],
                   env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The `! ` line `use` says of a copy whose checkout git could not
    read: it runs, not checked against its tag."""
    tag = tag_of(name)
    if tag is None or copy_checkout(copy_dir(tag, env), tag) != "unknown":
        return None
    return f"! {tag}: {_CHECKOUT_SAID['unknown']} — tjs versions"


def _switched_env(name: Optional[str], bindir: Optional[Path],
                  env: Mapping[str, str]) -> Dict[str, Optional[str]]:
    """What a switch sets: PATH (the bin folder first, the one entry an
    earlier `use` added gone), TAXJSON_USE and TAXJSON_USE_PATH (None:
    unset). The development checkout that is already the default adds
    and records nothing: it is the default."""
    rest = clean_path(env)
    if name == DEV and bindir is not None and dev_is_default(bindir, env):
        name = None
    if name is None or bindir is None:
        return {"PATH": os.pathsep.join(rest), USE_ENV: None,
                USE_PATH_ENV: None}
    return {"PATH": os.pathsep.join([str(bindir), *rest]), USE_ENV: name,
            USE_PATH_ENV: str(bindir)}


def dev_is_default(bindir: Path,
                   env: Optional[Mapping[str, str]] = None) -> bool:
    """The development checkout's tjs is the default already (the tjs on
    PATH outside any `use`)."""
    return _same(_which(clean_path(env)), _exe_in(bindir))


def use_code(name: Optional[str], env: Optional[Mapping[str, str]] = None,
             said: Sequence[str] = (), for_function: bool = False) -> str:
    """The shell text (bash, zsh, POSIX sh) that switches the shell that
    evals it to `name` (None: back to the default), then says `said` on
    stderr. `for_function`: its first line is USE_SENTINEL, which the
    shell function checks before it evals anything; else EMIT_HEADER
    (what `tjs use --emit` prints for a person's own eval)."""
    env = _env(env)
    tag, bindir = resolve(name, env)
    q = shlex.quote
    lines = [USE_SENTINEL if for_function else EMIT_HEADER]
    for var, val in _switched_env(tag, bindir, env).items():
        lines.append(f"unset {var}" if val is None
                     else f"export {var}={q(val)}")
    lines.append("hash -r 2>/dev/null || true")
    note = unchecked_note(tag, env) if tag and tag != DEV else None
    over = override_note(env)
    # (the switch's own line last, the variable that overrules it right
    # beside it)
    for text in ([note] if note else []) + list(said) + (
            [f"! {over}"] if over else []):
        lines.append(f"printf '%s\\n' {q(text)} >&2")
    return "\n".join(lines) + "\n"


def use_said(name: Optional[str],
             env: Optional[Mapping[str, str]] = None) -> str:
    """The one line a switch says."""
    if not (name or "").strip():
        return "this shell runs the default taxjson again"
    if name == DEV:
        dev = dev_dir(env)
        if dev is not None and dev_is_default(bin_dir(dev), env):
            return ("the development checkout is this shell's default "
                    "taxjson: nothing to switch")
    shown = "the development checkout" if name == DEV else \
        f"taxjson {tag_of(name) or name}"
    return (f"this shell now runs {shown}; tjs use alone goes back. One "
            f"project copy per version.")


def manager_exe(env: Optional[Mapping[str, str]] = None,
                argv0: Optional[str] = None) -> Path:
    """The `tjs` outside the versions folder that the shell function
    runs for `use`, and that an install records as the manager when no
    copy is: the one this command was started as (a link in ~/.local/bin
    keeps following its install); when that is a copy's (it can be
    uninstalled), the launcher, or was not started as `tjs`, the tjs on
    PATH outside any `use`, else the launcher beside this Python. A
    VersionsError when each of them is a copy's or the launcher."""
    env = _env(env)
    argv0 = sys.argv[0] if argv0 is None else argv0

    def usable(p: Optional[Path]) -> bool:
        return (p is not None and p.is_file() and os.access(p, os.X_OK)
                and install_of(p, env)["kind"] not in (COPY, "launcher"))
    own: Optional[Path] = None
    if argv0 and os.path.basename(argv0) in ("tjs", "taxjson"):
        if os.sep in argv0:
            own = Path(os.path.abspath(argv0))
        else:
            found = shutil.which(argv0, path=env.get("PATH"))
            own = Path(os.path.abspath(found)) if found else None
    for cand in (own, _which(clean_path(env)),
                 _exe_in(Path(sys.executable).parent)):
        if usable(cand):
            assert cand is not None
            return cand
    raise VersionsError(
        "this taxjson is a copy in the versions folder: there is no tjs "
        "outside it to name",
        "The shell function then runs the `tjs` on PATH.")


def shell_of(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """This user's shell, when `use --init` knows it (from $SHELL)."""
    name = os.path.basename(_env(env).get("SHELL", ""))
    return name if name in SHELLS else None


_FUNCTION = """\
{name}() {{
  case "${{1-}}" in
    use)
      __taxjson_use="$({fn}=1 {mgr} "$@")" && set -- 0 || set -- "$?"
      set -- "$1" "$__taxjson_use"
      unset __taxjson_use
      case "$2" in
        {sentinel}*) eval "$2" ;;
        "") ;;
        *) printf '%s\\n' "$2" ;;
      esac
      return "$1" ;;
    *) command {name} "$@" ;;
  esac
}}
"""


def init_code(shell: str, manager: Optional[Path]) -> str:
    """The shell function `tjs use --init` prints (bash and zsh: one
    POSIX text), for both names of the program. `use ...` runs in
    `manager` (a taxjson outside the versions folder that knows it), or
    with None in the `tjs` on PATH (the launcher or a copy's shim, which
    hand `use` to the manager: no path of a copy that can be uninstalled
    is written into a profile), with FUNCTION_ENV set, and what it
    prints is eval'd
    only when its first line is USE_SENTINEL: anything else (a help
    page, the function itself) is shown as text. Everything else runs
    the tjs on PATH (a copy's shim sends the version commands to the
    manager and a TAXJSON_VERSION naming another to that copy). It splits
    nothing: IFS does not matter."""
    if shell not in SHELLS:
        raise VersionsError(
            f"no shell function for {shell!r}",
            f"`tjs use` switches {' and '.join(SHELLS)} shells. In "
            f"another shell, name the version for one command: "
            f"TAXJSON_VERSION=vX.Y.Z tjs ... (fish: env "
            f"TAXJSON_VERSION=vX.Y.Z tjs ...)")
    head = (f"# taxjson: `tjs use vX.Y.Z` switches this shell (from "
            f"`tjs use --init {shell}`).\n")
    return head + "".join(
        _FUNCTION.format(
            name=n, fn=FUNCTION_ENV, sentinel=shlex.quote(USE_SENTINEL),
            mgr=shlex.quote(str(manager)) if manager else f"command {n}")
        for n in ("tjs", "taxjson"))


# What lib/compare_versions runs a version with: its launcher, the
# default's, a checkout's state and the environment a switch sets.
launcher_in = _exe_in
first_tjs = _which
checkout_at = _checkout_at
switched_env = _switched_env
proc_id = _proc_id


# -------------------------------------------------------------- override
def _runs_in_place(name: str, env: Mapping[str, str]) -> bool:
    """This taxjson IS what TAXJSON_VERSION names: that side-by-side
    copy, or the development checkout."""
    root = running_root()
    if root is None:
        return False
    if name == DEV:
        try:
            return _same(root, dev_dir(env))
        except VersionsError:
            return False
    return _pinned_tag(root, env) == name


def _chained(rest: Sequence[str], commands: Sequence[str]) -> Optional[str]:
    """The first word after a command that starts another one (`--` or a
    command's name), or None: the command stands alone."""
    return next((a for a in rest if a == "--" or a in commands), None)


def handed_over(cmd: Optional[str], rest: Sequence[str],
                commands: Sequence[str],
                env: Optional[Mapping[str, str]] = None,
                prog: str = "tjs") -> None:
    """A command line a copy's shim handed to this taxjson (the manager),
    marked TAXJSON_SHIM_FROM: one version command and nothing else, or it
    is refused: no part of a line typed in a shell that uses a copy runs
    in another version. `rest`: the words after the command."""
    env = _env(env)
    came = env.get(SHIM_FROM_ENV)
    if not came:
        return
    more = _chained(rest, commands)
    if cmd not in MANAGER_CMDS or more is not None:
        raise VersionsError(
            (f"{SHIM_FROM_ENV}={came} is set, and this is not one version "
             f"command alone (`{prog} {cmd}`" if cmd else
            f"{SHIM_FROM_ENV}={came} is set, and this is not one version "
            f"command alone (`{prog}`") + (
                f" with {more})" if more else ")"),
            f"A copy's shim sets {SHIM_FROM_ENV} on the version command "
            f"it hands to the default {prog}. In a shell that uses the "
            f"side-by-side copy {came}: the version commands run in the "
            f"default, each alone, anything else in {came}: run them "
            f"apart.",
            f"If no copy is in use, the variable is a leftover: unset "
            f"{SHIM_FROM_ENV}", "Nothing was run.")


def override(cmd: Optional[str], argv: Sequence[str],
             env: Optional[Mapping[str, str]] = None,
             commands: Sequence[str] = (), prog: str = "tjs",
             rest: Optional[Sequence[str]] = None) -> None:
    """TAXJSON_VERSION=NAME: re-execute NAME's `prog` with the same
    arguments (never returns), or return to run in place when this
    taxjson is NAME. The version commands ignore it, alone: a command
    line that starts with one and names another command after it (a
    chain; `commands`: every command's name) is refused, so no part of a
    command line ever runs in a version other than NAME. Not installed:
    a VersionsError naming `tjs install`; it never runs another version
    in NAME's place. The copy runs as under `use` (its bin/ shims first
    on PATH, TAXJSON_USE set) with TAXJSON_VERSION removed, so it cannot
    loop."""
    env = _env(env)
    want = (env.get(OVERRIDE_ENV) or "").strip()
    if not want:
        return
    if cmd in MANAGER_CMDS:
        # (`rest`: the words after the command, found by the caller's own
        # command index: a -C folder named like the command is no chain)
        more = _chained(list(argv) if rest is None else rest, commands)
        if more:
            raise VersionsError(
                f"{OVERRIDE_ENV}={want} with `{prog} {cmd}` and another "
                f"command ({more}) in one command line",
                f"`{prog} {cmd}` runs in this taxjson whatever "
                f"{OVERRIDE_ENV} says, the rest would not run in {want}: "
                f"run them apart.", "Nothing was run.")
        return
    posix_only(f"{OVERRIDE_ENV}")
    name = DEV if want == DEV else tag_of(want)
    if name is None:
        raise VersionsError(
            f"{OVERRIDE_ENV}={want} is not a version",
            "Give a release (vX.Y.Z) or dev, or unset it; `tjs versions` "
            "lists what is installed.", "Nothing was run.")
    if _runs_in_place(name, env):
        return
    try:
        _name, bindir = resolve(name, env)
    except VersionsError as e:
        # The release this taxjson is, exactly (its checkout at the tag,
        # no tracked file modified): it runs in place.
        build = ch.running_build()
        if name != DEV and build["release"] == name \
                and build["modified"] is False:
            return
        raise VersionsError(f"{OVERRIDE_ENV}={want}: {e.text}", *e.details,
                            "Nothing was run.") from None
    assert bindir is not None
    exe = bindir / prog
    if not (exe.is_file() and os.access(exe, os.X_OK)):
        raise VersionsError(
            f"{OVERRIDE_ENV}={want}: {name} has no `{prog}` ({exe})",
            "Nothing was run.")
    new = dict(env)
    new.pop(OVERRIDE_ENV, None)
    for var, val in _switched_env(name, bindir, env).items():
        if val is None:
            new.pop(var, None)
        else:
            new[var] = val
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    try:
        os.execve(str(exe), [str(exe), *argv], new)
    except OSError as e:
        raise VersionsError(f"{OVERRIDE_ENV}={want}: could not start "
                            f"{exe} ({e})", "Nothing was run.") from None


# --------------------------------------------------------------- install
def _repo_of(checkout: Path, env: Mapping[str, str],
             what: str = "tjs install vX.Y.Z") -> str:
    """The remote the releases are read from: TAXJSON_REPO, else the one
    the mirror was made from, else the `origin` of the checkout this
    taxjson runs from (where this install came from)."""
    repo = (env.get("TAXJSON_REPO") or "").strip()
    if not repo:
        # (the one repository this versions folder belongs to)
        repo = _pointer(REPOSITORY_FILE, env) or ""
    if not repo:
        mirror = mirror_dir(env)
        if mirror.is_dir() and not mirror.is_symlink():
            repo = (_git_mirror(mirror, "config", "--get",
                                "remote.origin.url") or "").strip()
    if not repo:
        repo = (_git_here(checkout, "remote", "get-url",
                          "origin") or "").strip()
    if not repo:
        raise VersionsError(
            f"{checkout} has no `origin` remote to clone a release from",
            f"Name the repository: TAXJSON_REPO=URL {what}")
    if "://" not in repo and ":" not in repo and not os.path.isabs(repo):
        repo = str((checkout / repo).resolve())     # a relative local path
    return repo


def _installer(env: Mapping[str, str], what: str, by_hand: str
               ) -> Tuple[Path, Path]:
    """(this taxjson's checkout, its install.sh): what builds the copies
    and moves the default."""
    checkout = running_root()
    installer = checkout / "install.sh" if checkout is not None else None
    if checkout is None or installer is None or not installer.is_file():
        raise VersionsError(
            "this taxjson has no installer beside it (it does not run "
            "from the installer's checkout)",
            f"Run `{what}` with a tjs that does, or run the installer: "
            f"{by_hand}")
    return checkout, installer


def install_plan(text: Optional[str],
                 env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What `tjs install TEXT` would do: {tag, channel, dir, state} and,
    when the copy is to be built, {installer, repo}. TEXT is a release,
    or stable, beta, latest: the installer resolves that name (`tag` and
    `dir` are then None: run_installer returns the release). Refusals:
    no version, not a version, a folder in the way, offline, no
    installer to run."""
    env = _env(env)
    posix_only("tjs install")
    layout_check(env)
    if not (text or "").strip():
        raise VersionsError(
            "which release? tjs install vX.Y.Z",
            "Or a channel's release: stable, beta, latest. `tjs channels "
            "all` lists the releases; `tjs versions` the ones installed.")
    from taxjson.lib.offline import offline_enabled
    name = str(text).strip()
    if name in ch.CHANNELS:
        if offline_enabled(env):
            raise VersionsError(
                f"{name} names a release of the repository, and "
                f"TAXJSON_OFFLINE is set",
                "Reading it needs the network: unset it for this "
                "command, or name an installed release (`tjs versions`).")
        checkout, installer = _installer(
            env, "tjs install", f"bash install.sh --add {name}")
        return {"tag": None, "channel": name, "dir": None,
                "state": "absent", "installer": installer,
                "repo": _repo_of(checkout, env), "checkout": checkout}
    tag = tag_of(text)
    if tag is None:
        raise VersionsError(
            f"{text!r} is not a release",
            "Give vX.Y.Z (a copy is exactly one release; `tjs channels "
            "all` lists them), or stable, beta, latest for that "
            "channel's release.")
    folder = copy_dir(tag, env)
    state, why = copy_state(folder, tag)
    plan: Dict[str, Any] = {"tag": tag, "channel": None, "dir": folder,
                            "state": state}
    if state == "installed":
        # Nothing to build, no network: the installer still looks at the
        # manager and the layout's file (run_installer), when there is
        # one beside this taxjson.
        with contextlib.suppress(VersionsError):
            checkout, installer = _installer(env, "tjs install", "")
            plan.update(installer=installer, checkout=checkout)
        return plan
    if state == "foreign":
        raise VersionsError(
            f"{folder} is in the way ({why})",
            "Move it aside, then run the install again.")
    if state == "broken" and "shim" in why:
        # Only its launcher scripts are gone: the installer writes them
        # again (no network, nothing built).
        checkout, installer = _installer(
            env, "tjs install", f"bash install.sh --add {tag}")
        plan.update(installer=installer, checkout=checkout)
        return plan
    holder = lock_holder(tag, env)
    if holder is not None:
        raise VersionsError(
            f"another install of {tag} is running (process {holder})",
            _lock_text(tag, env), "Nothing was done.")
    if offline_enabled(env):
        raise VersionsError(
            f"{tag} is not installed, and TAXJSON_OFFLINE is set",
            "An install downloads the release and its dependencies: "
            "unset it for this command.")
    checkout, installer = _installer(
        env, "tjs install", f"bash install.sh --add {tag}")
    plan.update(installer=installer, repo=_repo_of(checkout, env),
                checkout=checkout)
    return plan


def release_exists(plan: Mapping[str, Any]) -> None:
    """The release is a tag of the repository, asked before anything is
    cloned (one `git ls-remote`)."""
    tag, repo = plan["tag"], plan["repo"]
    # (nothing of the caller's git environment: a GIT_NAMESPACE or a
    # GIT_DIR of a hook would answer for another repository)
    env = {k: v for k, v in os.environ.items() if k not in _GIT_ELSEWHERE}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    try:
        r = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c",
             "core.hooksPath=/dev/null", "-C", str(plan["checkout"]),
             "ls-remote", "--tags", repo, f"refs/tags/{tag}"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VersionsError(f"could not read the releases of {repo} ({e})",
                            "Nothing was installed.", code=EXIT_FAILURE) from None
    if r.returncode != 0:
        lines = [x.strip() for x in (r.stderr or "").splitlines()
                 if x.strip()]
        raise VersionsError(
            f"could not read the releases of {repo}"
            + (f" ({lines[-1]})" if lines else ""),
            "Nothing was installed. Check the network, or name the "
            "repository: TAXJSON_REPO=URL", code=EXIT_FAILURE)
    if not r.stdout.strip():
        raise VersionsError(
            f"there is no release {tag} in {repo}",
            "`tjs channels all` lists the releases. Nothing was "
            "installed.")


def _child_env(env: Mapping[str, str], manager: bool = False
               ) -> Dict[str, str]:
    """The installer's environment: the caller's without another
    install's knobs, the versions folder named and, with `manager`, the
    tjs outside the versions folder that runs this command: the
    installer records it as the manager when there is none that works."""
    child = {k: v for k, v in env.items() if k not in _INSTALLER_SCRUB}
    child[VERSIONS_DIR_ENV] = str(versions_dir(env))
    if manager:
        with contextlib.suppress(VersionsError):
            child["TAXJSON_MANAGER"] = str(manager_exe(env))
    return child


def development_checkout(env: Optional[Mapping[str, str]] = None
                         ) -> Optional[Path]:
    """The checkout this taxjson runs from when it is a development one:
    a git checkout that is no copy and not the older install's folder.
    Its installer is unreleased code."""
    env = _env(env)
    root = running_root()
    if root is None or running_pinned() is not None \
            or not ch.is_checkout(root):
        return None
    old = old_install(env)
    if old is not None and _same(root, Path(old)):
        return None
    # An older install elsewhere (a TAXJSON_DIR this shell does not
    # name): the installer's clone, with its venv, at a release tag and
    # on no branch. A development checkout is on a branch.
    if ((root / "venv").is_dir()
            and _git_here(root, "symbolic-ref", "-q", "HEAD") is None
            and (_git_here(root, "describe", "--tags", "--exact-match",
                           "HEAD") or "").strip().startswith("v")):
        return None
    return root


def development_said(env: Optional[Mapping[str, str]] = None,
                     repo: Optional[str] = None) -> List[str]:
    """What a version command typed to a development checkout says
    first: which checkout, that its unreleased installer does the work,
    where the releases come from. Nothing for a release."""
    root = development_checkout(env)
    if root is None:
        return []
    commit = (_git_here(root, "rev-parse", "--short", "HEAD") or "?").strip()
    lines = [f"This tjs is a development checkout, not a release: {root} "
             f"@ {commit}",
             "  Its own installer (install.sh there, unreleased) does the "
             "work."]
    if repo:
        lines.append(f"  The releases come from: {repo}")
    return lines


def run_installer(plan: Mapping[str, Any],
                  env: Optional[Mapping[str, str]] = None) -> str:
    """Build the copy: this taxjson's install.sh, `--add TAG` (or the
    channel's name, which it resolves and says), on this terminal. It
    moves no link and remembers nothing; a build that fails leaves no
    folder. Checked after: the folder is an installed copy, or the
    install failed (exit 1). Returns the release."""
    import tempfile
    env = _env(env)
    tag, folder = plan["tag"], plan["dir"]
    child = _child_env(env, manager=True)
    if plan.get("repo"):
        child["TAXJSON_REPO"] = str(plan["repo"])
    name = tag or plan["channel"]
    with tempfile.TemporaryDirectory(prefix="taxjson-install-") as tmp:
        said = Path(tmp) / "release"
        if tag is None:
            child["TAXJSON_RESOLVED_FILE"] = str(said)
        try:
            rc = subprocess.run(
                ["bash", str(plan["installer"]), "--add", name],
                env=child, stdin=subprocess.DEVNULL).returncode
        except OSError as e:
            raise VersionsError(f"could not run the installer ({e})",
                                "Nothing was installed.", code=EXIT_FAILURE) from None
        if tag is None:
            try:
                tag = tag_of(said.read_text(encoding="utf-8"))
            except OSError:
                tag = None
            if tag is None:
                raise VersionsError(
                    f"{name} was not installed (the installer stopped, "
                    f"exit {rc}, before it named {name}'s release: its "
                    f"messages are above)", "Nothing was installed.",
                    code=EXIT_INPUT if rc == EXIT_INPUT else EXIT_FAILURE)
            folder = copy_dir(tag, env)
    state, why = copy_state(folder, tag)
    if rc == EXIT_INPUT and lock_holder(tag, env) is not None:
        raise VersionsError(
            f"another install of {tag} is running (process "
            f"{lock_holder(tag, env)})",
            _lock_text(tag, env), "Nothing was done.")
    if rc != 0 and state == "installed":
        raise VersionsError(
            f"{tag} is installed, but the installer stopped (exit {rc}: "
            f"its messages are above)",
            "`tjs versions` shows the state now.",
            code=EXIT_INPUT if rc == EXIT_INPUT else EXIT_FAILURE)
    if rc != 0 or state != "installed":
        left = ("Nothing is left of it." if state == "absent" else
                # (a broken copy that was to be built again: put back)
                f"{folder} is as it was, broken ({why}): when the cause "
                f"above is gone, tjs install {tag} builds it again"
                if state == "broken" else
                f"{folder} is left ({why}): tjs uninstall {tag}")
        # (exit 2: refused, nothing done: a lock that is held, a usage
        # error; 1: a build or a fetch that failed)
        raise VersionsError(
            f"{tag} was not installed"
            + (f" (the installer stopped, exit {rc}: its messages are "
               f"above)" if rc else f" ({why})"), left,
            code=EXIT_INPUT if rc == EXIT_INPUT else EXIT_FAILURE)
    return str(tag)


# --------------------------------------------------------------- default
def default_plan(text: Optional[str],
                 env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What `tjs default TEXT` would do: {tag, dir, previous, installer}.
    Refused: no release (the development checkout, a channel's name, a
    path), a copy that is not installed or is not its release any more
    (`resolve`, as `tjs use` checks it)."""
    env = _env(env)
    posix_only("tjs default")
    layout_check(env)
    name = (text or "").strip()
    if name == DEV:
        raise VersionsError(
            "the default is an installed release, never the development "
            "checkout",
            "This shell: tjs use dev (or `source setup.sh` in the "
            "checkout).")
    tag = tag_of(name)
    if tag is None:
        raise VersionsError(
            f"{name!r} is not a version",
            "Give an installed release (vX.Y.Z): `tjs versions` lists "
            "them. A channel's release is installed first: tjs install "
            "stable.")
    resolve(tag, env)
    _checkout, installer = _installer(
        env, "tjs default", f"bash install.sh --default {tag}")
    return {"tag": tag, "dir": copy_dir(tag, env),
            "previous": default_tag(env), "installer": installer}


def run_default(plan: Mapping[str, Any],
                env: Optional[Mapping[str, str]] = None,
                quiet: bool = False) -> None:
    """Move the default: this taxjson's install.sh, `--default TAG` (the
    file, then the launchers, under the versions folder's lock; it says
    what it did, unless `quiet`). Checked after: the default file names
    the release, or the move failed."""
    env = _env(env)
    tag = plan["tag"]
    try:
        r = subprocess.run(
            ["bash", str(plan["installer"]), "--default", tag],
            env=_child_env(env, manager=True), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if quiet else None)
    except OSError as e:
        raise VersionsError(f"could not run the installer ({e})",
                            "The default was not changed.", code=EXIT_FAILURE) from None
    # What is said is what the default's file says now, read after the
    # installer ended (it writes that file last).
    now = default_tag(env)
    if r.returncode == 0 and now == tag:
        return
    why = (f"the installer stopped (exit {r.returncode}: its messages are "
           f"above)" if r.returncode else
           "the installer ended without writing the default's file")
    if now == tag and now != plan["previous"]:
        raise VersionsError(
            f"the default is {tag} now, but {why}",
            "`tjs versions` shows the state.", code=EXIT_FAILURE)
    raise VersionsError(
        f"the default was not changed: {why}",
        f"The default is {now}, as before." if now
        else "No default is set, as before.",
        code=EXIT_INPUT if r.returncode == EXIT_INPUT else EXIT_FAILURE)


# What a reading of the remote that failed is, by the installer's words.
_NOT_READ = (("is not the commit this machine read before",
              "a release tag of the repository moved"),
             ("come from another repository", "another repository is named"),
             ("is not the releases mirror", "the mirror is damaged"),
             ("is not the mirror of", "the mirror is of another repository"))


def read_mirror(env: Optional[Mapping[str, str]] = None
                ) -> Tuple[bool, str]:
    """Read the remote into the versions folder's mirror, made when
    there is none, as an install does: this taxjson's install.sh
    `--mirror` (its locks, its refusal of a release tag that moved).
    (True, "") when it worked, else (False, why): "offline: ..." when
    the repository was not asked or not reached, "not read: ..." for
    anything else (a moved tag, another repository, a damaged mirror)."""
    from taxjson.lib.offline import offline_enabled
    if offline_enabled(env):
        return False, "offline: TAXJSON_OFFLINE is set"
    env = _env(env)
    try:
        checkout, installer = _installer(env, "tjs channels", "")
        child = _child_env(env)
        child["TAXJSON_REPO"] = _repo_of(checkout, env, "tjs channels")
        r = subprocess.run(["bash", str(installer), "--mirror"], env=child,
                           capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
    except VersionsError as e:
        return False, f"not read: {e.text}"
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"not read: the installer could not be run ({e})"
    if r.returncode == 0:
        return True, ""
    text = re.sub(r"\x1b\[[0-9;]*m", "", r.stderr or "")
    said = next((ln.strip()[1:].strip() for ln in text.splitlines()
                 if ln.strip().startswith("✗")), "")
    for needle, what in _NOT_READ:
        if needle in text:
            # (the installer's own sentence, whole: tjs upgrade --dry-run)
            return False, (f"not read: {what} (`tjs upgrade --dry-run` "
                           f"says it in full)")
    if "Could not read the releases" in text:
        return False, "offline: the repository could not be reached"
    return False, f"not read: {said or f'the installer exited {r.returncode}'}"


# --------------------------------------------------------------- upgrade
# The mark of `tjs upgrade`'s private copy of the installer (install.sh
# SELF_MARK).
UPGRADE_MARK = ".taxjson-upgrade-copy"


def _sweep_upgrade_copies(tmp: Path, older_than: float = 86400.0) -> None:
    """Remove what a killed `tjs upgrade` left in the temporary folder:
    only folders named taxjson-upgrade-*, this user's own, a day old or
    more (never a run that has just started), that hold install.sh and
    this command's mark, nothing else."""
    now = time.time()
    try:
        found = list(tmp.glob("taxjson-upgrade-*"))
    except OSError:
        return
    for folder in found:
        try:
            st = folder.lstat()
            if (not folder.is_dir() or folder.is_symlink()
                    or st.st_uid != os.getuid()
                    or now - st.st_mtime < older_than
                    or sorted(p.name for p in folder.iterdir())
                    != [UPGRADE_MARK, "install.sh"]
                    or (folder / "install.sh").is_symlink()
                    or (folder / UPGRADE_MARK).is_symlink()):
                continue
            (folder / "install.sh").unlink()
            (folder / UPGRADE_MARK).unlink()
            folder.rmdir()
        except OSError:
            continue


def upgrade_plan(text: Optional[str], dry_run: bool = False,
                 env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What `tjs upgrade [TEXT]` runs: {name, argv, installer, repo,
    dry_run}: this taxjson's install.sh with no mode option (the
    remembered channel), `--channel NAME` (stable, beta, latest: followed
    from now on) or `--version vX.Y.Z` (that release, once). Refused:
    anything else (dev: there is no such channel), offline (the releases
    are read from the remote, never from an earlier reading), no
    installer beside this taxjson."""
    env = _env(env)
    posix_only("tjs upgrade")
    layout_check(env)
    name = (text or "").strip()
    argv: List[str] = []
    if name == DEV:
        raise VersionsError(
            "there is no dev channel: an install is a release",
            "The newest release as soon as it is tagged: tjs upgrade "
            "latest. The main branch itself: a git clone and "
            "scripts/dev-setup.sh (`tjs use dev` switches a shell to "
            "it).")
    if name in ch.CHANNELS:
        argv = ["--channel", name]
    elif name:
        tag = tag_of(name)
        if tag is None:
            raise VersionsError(
                f"{name!r} is neither a channel nor a release",
                "Give stable, beta or latest (the channel this machine "
                "follows from now on), a release vX.Y.Z (that one, "
                "once), or nothing (the remembered channel).")
        argv = ["--version", tag]
    from taxjson.lib.offline import offline_enabled
    if offline_enabled(env):
        raise VersionsError(
            "an upgrade reads the releases of the repository, and "
            "TAXJSON_OFFLINE is set",
            "Unset it for this command. An installed release needs no "
            "network: tjs default vX.Y.Z (`tjs versions` lists them).")
    checkout, installer = _installer(
        env, "tjs upgrade",
        'bash -c "$(curl -fsSL https://taxjson.com/install.sh)"')
    return {"name": name or None, "argv": argv, "installer": installer,
            "repo": _repo_of(checkout, env, "tjs upgrade"),
            "dry_run": dry_run}


def rebuild_plan(text: Optional[str],
                 env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What `tjs install vX.Y.Z --rebuild` runs: this taxjson's
    install.sh `--add vX.Y.Z --rebuild` (run_upgrade: it takes the
    command's place, for the copy rebuilt may be the one running it).
    Refused: no release named, one that is not installed, offline."""
    env = _env(env)
    posix_only("tjs install --rebuild")
    layout_check(env)
    tag = tag_of(text)
    if tag is None:
        raise VersionsError(
            "--rebuild builds an installed release again: which? "
            "tjs install vX.Y.Z --rebuild",
            "`tjs versions` lists the releases installed.")
    state, why = copy_state(copy_dir(tag, env), tag)
    if state not in ("installed", "broken"):
        raise VersionsError(
            f"{tag} is not installed ({why or state}): there is nothing "
            f"to build again", f"Install it: tjs install {tag}")
    from taxjson.lib.offline import offline_enabled
    if offline_enabled(env):
        raise VersionsError(
            "a rebuild downloads the release's dependencies, and "
            "TAXJSON_OFFLINE is set", "Unset it for this command.")
    checkout, installer = _installer(
        env, "tjs install --rebuild",
        f"bash install.sh --add {tag} --rebuild")
    return {"name": tag, "argv": ["--add", tag, "--rebuild"],
            "installer": installer,
            "repo": _repo_of(checkout, env, f"tjs install {tag} --rebuild"),
            "dry_run": False}


def run_upgrade(plan: Mapping[str, Any],
                env: Optional[Mapping[str, str]] = None) -> None:
    """Become the installer (it does not return): a private temporary
    copy of this taxjson's install.sh takes this process's place, so no
    program is running from the folder of an older install when the
    installer removes it, and the installer says everything itself. The
    installer removes its temporary folder when it ends (it knows the
    folder by its own path); what a killed one left is swept here."""
    import tempfile
    env = _env(env)
    _sweep_upgrade_copies(Path(tempfile.gettempdir()))
    child = {k: v for k, v in env.items()
             if k not in _INSTALLER_SCRUB or k in _UPGRADE_KEEPS}
    child[VERSIONS_DIR_ENV] = str(versions_dir(env))
    # (what this shell is switched to: the installer says it at the end,
    # as `tjs default` does; it unsets TAXJSON_VERSION for itself)
    child.pop("TAXJSON_SHELL_OVERRIDE", None)
    if (env.get(OVERRIDE_ENV) or "").strip():
        child["TAXJSON_SHELL_OVERRIDE"] = env[OVERRIDE_ENV].strip()
    child["TAXJSON_REPO"] = str(plan["repo"])
    with contextlib.suppress(VersionsError):
        child["TAXJSON_MANAGER"] = str(manager_exe(env))
    if plan["dry_run"]:
        child["TAXJSON_DRY_RUN"] = "1"
    try:
        tmp = Path(tempfile.mkdtemp(prefix="taxjson-upgrade-"))
        script = tmp / "install.sh"
        shutil.copyfile(plan["installer"], script)
        # (the mark by which the installer, and the sweep above, know
        # the folder for this command's own: never a folder of the
        # user's that merely has the name)
        sw.write_atomic(tmp / UPGRADE_MARK, "written by tjs upgrade\n")
    except OSError as e:
        raise VersionsError(
            f"could not copy the installer to a temporary folder ({e})",
            "Nothing was changed.", code=EXIT_FAILURE) from None
    bash = shutil.which("bash", path=env.get("PATH"))
    if bash is None:
        shutil.rmtree(tmp, ignore_errors=True)
        raise VersionsError("there is no bash on PATH to run the installer",
                            "Nothing was changed.", code=EXIT_FAILURE)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execve(bash, ["bash", str(script), *plan["argv"]], child)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise VersionsError(f"could not run the installer ({e})",
                            "Nothing was changed.", code=EXIT_FAILURE) from None


# ------------------------------------------------------------- uninstall
def uninstall_check(text: Optional[str],
                    env: Optional[Mapping[str, str]] = None
                    ) -> Tuple[str, Path]:
    """(tag, folder) of the side-by-side copy `tjs uninstall TEXT`
    deletes, or a refusal: only `<versions folder>/vX.Y.Z` itself, a real
    folder (not a link) holding the marker `tjs install` wrote — never
    the production copy, a path, the copy that is running or the one
    this shell uses."""
    env = _env(env)
    layout_check(env)
    tag = tag_of(text)
    if tag is None:
        raise VersionsError(
            f"{text!r} is not a version",
            "Give the version of a side-by-side copy (vX.Y.Z), never a "
            "path; `tjs versions` lists them.")
    root = versions_dir(env)
    folder = root / tag
    if folder.is_symlink():
        raise VersionsError(f"{folder} is a symbolic link, not a copy: "
                            f"not removed")
    if not folder.is_dir():
        raise VersionsError(f"{tag} is not installed side by side "
                            f"(nothing at {folder})",
                            "`tjs versions` lists what is.")
    ours = (_marker(folder, ch.PINNED_MARKER) == tag
            or _marker(folder, ch.BUILDING_MARKER) == tag
            or (lock_dir(tag, env) / "building").is_file()
            # (its marker damaged, its checkout at the tag: copy_state)
            or copy_state(folder, tag)[0] == "broken")
    try:
        inside = folder.resolve().parent == root.resolve()
    except OSError:
        inside = False
    if not ours or not inside:
        raise VersionsError(
            f"{folder} is not a copy `tjs install` made (no "
            f"{ch.PINNED_MARKER} naming {tag}): not removed",
            "Remove it by hand if it is yours to remove.")
    if _same(folder, ch.prod_dir(env)):
        raise VersionsError(f"{folder} is this machine's production copy: "
                            f"not removed")
    if _pointer(DEFAULT_FILE, env) == "":
        raise VersionsError(
            f"{versions_dir(env) / DEFAULT_FILE} is damaged or cannot be "
            f"read: whether {tag} is the default is not known: not removed",
            "Write it again first: tjs default vX.Y.Z")
    if default_tag(env) == tag:
        raise VersionsError(
            f"{tag} is the default: not removed",
            f"Make another release the default first: tjs default vX.Y.Z "
            f"(`tjs versions` lists them), then tjs uninstall {tag}")
    hands_on = False
    if manager(env)["version"] == tag:
        if manager_successor(tag, env) is None:
            raise VersionsError(
                f"{tag} runs the version commands (tjs versions, install, "
                f"use, default, uninstall) for every copy: not removed",
                "It stays while no other installed release has them: "
                "install one first (tjs install latest).")
        hands_on = True
    holder = lock_holder(tag, env)
    if holder is not None:
        raise VersionsError(
            f"{tag} is being installed (process {holder}): not removed",
            _lock_text(tag, env))
    if _same(folder, running_root()) and not hands_on:
        raise VersionsError(
            f"{tag} is the taxjson running this command",
            "Run it from the default: tjs use, then tjs uninstall "
            f"{tag}")
    shell = install_of(_which(path_entries(env)), env)
    if env.get(USE_ENV) == tag or (shell["dir"]
                                   and _same(Path(shell["dir"]), folder)):
        raise VersionsError(
            f"this shell uses {tag}",
            f"Go back to the default first: tjs use, then tjs uninstall "
            f"{tag}")
    return tag, folder


def manager_successor(tag: str, env: Optional[Mapping[str, str]] = None
                      ) -> Optional[str]:
    """The copy that takes the manager's role when `tag`, the manager, is
    uninstalled: the newest other installed copy, still its release,
    whose release has the version commands. None when there is none."""
    env = _env(env)
    for r in copies(env):
        if r["version"] != tag and can_manage(r):
            return str(r["version"])
    return None


def can_manage(row: Mapping[str, Any]) -> bool:
    """A copy (its row of `copies`) can be the manager, by the rule
    install.sh mgr_tag_ok applies too (`_manager_problem`)."""
    return _manager_problem(Path(row["dir"]), row["version"],
                            row.get("checkout")) is None


def _manager_problem(folder: Path, tag: str, checkout: Optional[str] = None,
                     recorded: bool = False) -> Optional[str]:
    """Why the copy `folder` of `tag` cannot run the version commands for
    every copy, or None: the rule install.sh mgr_tag_ok applies, and a
    copy's shim (and the launcher) before it names one: the folder (no
    link) marked as the tag (one_line), its venv/bin/tjs a program, its
    release has the version commands for this layout, its checkout
    exactly its tag (not moved, not modified, and git says so; `checkout`:
    copy_checkout's answer when it is known). Its bin/ shims are not
    needed: the manager is run by its venv/bin/tjs (TJ-5632).

    `recorded`: the copy the manager file names, as a shim reads it
    before it hands one a command: a checkout seen moved or modified is
    refused, one git cannot read is not checked (as for TAXJSON_VERSION);
    the installer records only a copy at its tag."""
    exe = bin_dir(folder) / "tjs"
    if (folder.is_symlink() or _marker(folder, ch.PINNED_MARKER) != tag
            or not exe.is_file() or not os.access(exe, os.X_OK)):
        return "the copy is not installed, or its program is gone"
    if not knows_layout(folder):
        # (a copy's shim refuses it the same way: never handed one)
        return "its release has no version commands"
    state = checkout or copy_checkout(folder, tag)
    if state == "at-tag" or (recorded and state == "unknown"):
        return None
    return _CHECKOUT_SAID.get(state, _CHECKOUT_SAID["unknown"])


def move_manager(tag: str, env: Optional[Mapping[str, str]] = None) -> Path:
    """The manager file names `tag` (written beside, renamed over);
    returns that copy's program."""
    root = versions_dir(env)
    try:
        sw.write_atomic(root / MANAGER_PTR, tag + "\n",
                        suffix=f".new.{os.getpid()}")
    except OSError as e:
        raise VersionsError(f"could not write {root / MANAGER_PTR} ({e})",
                            "Nothing was removed.", code=EXIT_FAILURE) from None
    return bin_dir(copy_dir(tag, env)) / "tjs"


def remove(tag: str, folder: Path,
           env: Optional[Mapping[str, str]] = None) -> None:
    """Delete the copy: renamed out of the list first (a hidden name in
    the versions folder), then removed, so a removal that stops part-way
    never leaves a folder `tjs versions` lists. A default or a manager
    that came to name it meanwhile gets it back: not removed."""
    hidden = folder.parent / f".removing-{tag}-{os.getpid()}"
    try:
        os.rename(folder, hidden)
    except OSError as e:
        raise VersionsError(f"could not remove {folder} ({e})",
                            "Nothing was removed.", code=EXIT_FAILURE) from None
    named = ("the default" if default_tag(env) == tag else
             "the manager" if manager(env)["version"] == tag else None)
    if named:
        try:
            os.rename(hidden, folder)
        except OSError as e:
            raise VersionsError(
                f"{tag} became {named} while it was being removed, and "
                f"could not be put back ({e})",
                f"Put it back by hand: mv {hidden} {folder}",
                code=EXIT_FAILURE) from None
        raise VersionsError(f"{tag} became {named} meanwhile: not removed",
                            "`tjs versions` shows the state now.")
    try:
        shutil.rmtree(hidden)
    except OSError as e:
        raise VersionsError(
            f"{tag} is uninstalled, but part of it is left ({e})",
            f"Remove the rest by hand: {hidden}", code=EXIT_FAILURE) from None
    # The lock a dead build left (uninstall_check refused a live one's):
    # its files by name, then the folder.
    lock = folder.parent / f".{tag}.lock"
    if lock.is_dir() and not lock.is_symlink():
        for name in ("pid", "building"):
            try:
                (lock / name).unlink()
            except OSError:
                pass
        for sub in ("takeover",):
            try:
                (lock / sub).rmdir()
            except OSError:
                pass
        try:
            lock.rmdir()
        except OSError:
            pass
