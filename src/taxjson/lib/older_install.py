"""An install of the layout before the copies, and its removal (`tjs
uninstall --older-install`).

That layout was one git checkout with its own virtualenv in
~/.local/share/taxjson (TAXJSON_DIR named another place), with `tjs` and
`taxjson` links into it. `tjs upgrade` converts such a machine (install.sh:
the release is built as a copy, the launchers replace the links) and
leaves the folder where it is, untouched. Removing it is an act of the
user's, here:

- `not_one`: the folder is positively an older install of taxjson (a
  checkout of this machine's repository, on no branch, whose venv is an
  install of this very folder, holding nothing of the machine's own
  places), or the reason it is not: nothing else is ever removed;
- `still_run_by`, `reached_by`: what still leads into the folder (a
  `tjs` on PATH, the manager, a running process): while anything does,
  or where it cannot be told, nothing is removed;
- `look`: what was compared and what was found beside the release's own
  files and what the installer and Python make. It informs the question
  the command asks; it is no proof. It never opens a special file, never
  follows a link, and gives every git call a time limit;
- `remove`: the folder is marked, renamed aside and emptied through
  directory descriptors, never following a link and never entering
  another file system; only directories are given their owner's rwx.
  `leftovers` finds what a removal that was stopped left (by its mark,
  which names the folder): to be finished, or, stopped before it
  deleted anything, to be put back.
"""
import os
import re
import stat
import subprocess
import textwrap
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from taxjson.lib.exit_codes import EXIT_FAILURE
from taxjson.lib import channels as ch
from taxjson.lib import safe_write as sw
from taxjson.lib import versions as vs

# The file a folder being removed carries: its first line, then the
# folder it was.
MARK = ".taxjson-removing"
SIGN = "taxjson: an older install that `tjs uninstall --older-install` is removing"
# The name a folder is renamed to before it is emptied (a free one of
# these: NAME, NAME.1, NAME.2 ...), beside the folder.
ASIDE = ".taxjson-older-install.removing"
_ASIDE_RE = re.compile(re.escape(ASIDE) + r"(\.\d+)?\Z")
# Seconds a git call of the look may take.
GIT_LIMIT = 20
# Lines of findings shown; the rest is counted.
SHOWN = 12
# The bytes of a script that are read to see whether it names the folder.
SCRIPT_READ = 65536
# The width the page before the question is wrapped at.
WIDTH = 110
# What git itself makes at the top of a repository's .git.
_GIT_NAMES = frozenset((
    "HEAD", "FETCH_HEAD", "ORIG_HEAD", "config", "description", "hooks",
    "info", "objects", "refs", "packed-refs", "index", "logs", "branches",
    "COMMIT_EDITMSG", "MERGE_HEAD", "MERGE_MSG", "MERGE_MODE", "AUTO_MERGE",
    "CHERRY_PICK_HEAD", "REVERT_HEAD", "REBASE_HEAD", "BISECT_LOG",
    "rebase-merge", "rebase-apply", "sequencer", "worktrees", "modules",
    "shallow", "gc.log", "index.lock"))
_UNDER_WAY = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
              "rebase-merge", "rebase-apply")
# What setuptools writes into a project's .egg-info folder.
_EGG_FILES = frozenset(("PKG-INFO", "SOURCES.txt", "dependency_links.txt",
                        "entry_points.txt", "requires.txt", "top_level.txt"))
# What the look cannot see: said on the page, before the question.
UNSEEN = ("This look cannot see: a commit that no branch, tag, stash or "
          "reflog names any more; a file under a name git itself made "
          "inside .git; a package's file changed by hand; a wrapper "
          "script, an alias or a cron line elsewhere that starts this "
          "install by its path (it stops working); a repository that "
          "borrows its objects (git clone --shared: it loses them).")


def shown(name: str) -> str:
    """A file name as it is printed: control characters escaped (a
    name may hold a newline, or a terminal's escape sequence)."""
    return "".join(c if c.isprintable() else
                   c.encode("unicode_escape").decode("ascii") for c in name)


def place(env: Optional[Mapping[str, str]] = None) -> Path:
    """Where an older install is looked for: TAXJSON_DIR, an absolute
    path, else ~/.local/share/taxjson. A TAXJSON_DIR that is set and is
    not an absolute path is refused: never the default place in its
    stead."""
    env = os.environ if env is None else env
    named = env.get("TAXJSON_DIR")
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    if named is None or named == "":
        return home / ".local" / "share" / "taxjson"
    if not os.path.isabs(named):
        raise vs.VersionsError(
            f"TAXJSON_DIR={named} is not an absolute path",
            "A relative folder names another place from each folder a "
            "command runs in. Nothing was touched.")
    return Path(named)                  # (as typed: nothing is stripped)


def find(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """The folder at the place that has a venv/ and is no copy, by its
    real path (resolved once: everything else is beside that), or None.
    Whether it IS an older install: `not_one`."""
    where = place(env)
    old = vs.old_install(env)
    if not old:
        return None
    real = Path(os.path.realpath(where))
    return real if real.is_dir() else None


# --------------------------------------------------------------- what it is
def _git(old: Path, *args: str) -> Optional[str]:
    """git there, read only, within GIT_LIMIT seconds; None when it
    fails, is not there or takes longer."""
    env = {k: v for k, v in os.environ.items()
           if k not in vs._GIT_ELSEWHERE}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    try:
        r = subprocess.run(
            # (its own .git, named: git never walks up to a repository
            # the folder is inside of)
            ["git", f"--git-dir={old / '.git'}", f"--work-tree={old}",
             "-c", "core.fsmonitor=false", "-c",
             "core.hooksPath=/dev/null", "-C", str(old), *args],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=GIT_LIMIT, env=env, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _within(inner: str, outer: str) -> bool:
    """`inner` is `outer` or is inside it (both real paths)."""
    return (inner + os.sep).startswith(outer.rstrip(os.sep) + os.sep)


def _regular(path: Any) -> bool:
    """A regular file, not a link (a record is never read from a pipe,
    which would hang the command)."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _installs_itself(real: Path) -> bool:
    """The folder's venv holds a taxjson that is an install of this very
    folder: pip's own record of an editable install (direct_url.json in
    taxjson's .dist-info), or setuptools' older link file."""
    import glob
    import json
    from urllib.parse import unquote, urlsplit
    site = glob.glob(str(real / "venv" / "lib" / "python*" / "site-packages"))
    for sp in site:
        for rec in glob.glob(os.path.join(sp, "taxjson-*.dist-info",
                                          "direct_url.json")):
            if not _regular(rec):
                continue
            try:
                with open(rec, encoding="utf-8") as f:
                    url = urlsplit(str(json.load(f).get("url", "")))
            except (OSError, ValueError, AttributeError):
                continue
            # (pip writes the folder percent-encoded: a space, an accent)
            if url.scheme == "file" and url.netloc in ("", "localhost") \
                    and os.path.realpath(unquote(url.path)) == str(real):
                return True
        link = os.path.join(sp, "taxjson.egg-link")
        if not _regular(link):
            continue
        try:
            with open(link, encoding="utf-8") as f:
                first = f.readline().strip()
        except OSError:
            continue
        if first and _within(os.path.realpath(first), str(real)):
            return True
    return False


def not_one(old: Path, env: Optional[Mapping[str, str]] = None
            ) -> Optional[str]:
    """Why the folder is NOT taken for an older install of taxjson (it
    is then never removed by this command), or None when everything
    holds (a shell standing in it is `reached_by`'s to say): it is a
    git checkout with a .git folder of its own; its
    origin is this versions folder's repository, or its HEAD is a commit
    of that repository's mirror; its HEAD is on no branch (what the
    installer left: a clone on a branch, a development clone or the
    older installer's dev channel, is not removed here); its venv has a
    tjs and is an install of this very folder; and it neither is nor
    holds the home folder, the versions folder, the launchers' folder,
    a copy, the development checkout, or the taxjson running."""
    env = os.environ if env is None else env
    real = str(old)
    home = os.path.realpath(env.get("HOME") or str(Path.home()))
    mine = [("the home folder", home),
            ("the versions folder", os.path.realpath(vs.versions_dir(env))),
            ("the folder of the launchers",
             os.path.realpath(vs.launcher_dir(env)))]
    root = vs.running_root()
    if root is not None:
        mine.append(("the taxjson that runs this command",
                     os.path.realpath(root)))
    try:
        dev = vs.dev_dir(env)
    except vs.VersionsError:
        dev = None
    if dev is not None:
        mine.append(("the development checkout", os.path.realpath(dev)))
    for what, path in mine:
        if _within(path, real):
            return f"it is, or holds, {what} ({path})"
    if vs._marker(old, ch.PINNED_MARKER) is not None:
        return "it is a copy of the versions folder's kind"
    git = old / ".git"
    if git.is_symlink() or not git.is_dir():
        return "it is no git checkout with a .git folder of its own"
    head = (_git(old, "rev-parse", "-q", "--verify", "HEAD^{commit}")
            or "").strip()
    if not head:
        return "git cannot read its repository"
    if _git(old, "symbolic-ref", "-q", "HEAD") is not None:
        return ("its checkout is on a branch (a development clone, or the "
                "older installer's dev channel): this command removes only "
                "an install left at a commit, on no branch")
    url = (_git(old, "config", "--local", "--get", "remote.origin.url")
           or "").strip()
    repo = vs._pointer(vs.REPOSITORY_FILE, env) or ""
    mirror = vs.mirror_dir(env)
    in_mirror = (mirror.is_dir() and vs._git_mirror(
        mirror, "cat-file", "-e", f"{head}^{{commit}}") is not None)
    if not ((repo and url == repo) or in_mirror):
        return ("it is not a checkout of this machine's taxjson repository "
                "(its origin is another, and its commit is not one of that "
                "repository's)")
    venv = old / "venv" / "bin"
    if not ((venv / "tjs").is_file() or (venv / "taxjson").is_file()):
        return "its venv has no tjs"
    if not _installs_itself(old):
        return ("its venv is not an install of this folder (no record of "
                "an editable install of taxjson from it)")
    return None


# ------------------------------------------------------------ what reaches it
def _needles(old: Path, env: Mapping[str, str]) -> List[str]:
    """How a script or a command line names the folder's venv: by its
    real path, by the place as it is spelled (TAXJSON_DIR, the default
    place: it may be a link), and by either below the home folder (as
    spelled, and its real path), which `$HOME/` or `~/` stands before."""
    real = os.path.realpath(old)
    spelled = [real]
    try:
        spelled.append(str(place(env)).rstrip("/"))
    except vs.VersionsError:
        pass
    homes = [h.rstrip("/") for h in (env.get("HOME") or str(Path.home()),)]
    homes.append(os.path.realpath(homes[0]))
    out: List[str] = []
    for sp in dict.fromkeys(spelled):
        out.append(sp + "/")
        for h in homes:
            if h and _within(sp, h) and sp != h:
                out.append(os.path.relpath(sp, h) + "/venv/")
    return list(dict.fromkeys(out))


def _names_it(exe: str, needles: List[str]) -> Tuple[Optional[bool], str]:
    """A script names the folder (`_needles`): (True / False, ""); (None,
    why) when that cannot be told: it cannot be read, or it is longer
    than what is read and does not name it there."""
    try:
        with open(exe, "rb") as f:
            data = f.read(SCRIPT_READ + 1)
    except OSError:
        return None, "it cannot be read"
    text = data[:SCRIPT_READ].decode("utf-8", "replace")
    if vs.LAUNCH_SIGN in text or vs.SHIM_SIGN in text:
        return False, ""
    if any(n in text for n in needles):
        return True, ""
    if len(data) <= SCRIPT_READ:
        return False, ""
    return None, ("it is a program, not a script, too long to read whole"
                  if b"\0" in data else "it is too long to read whole")


def still_run_by(old: Path, env: Optional[Mapping[str, str]] = None
                 ) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """Which `tjs` or `taxjson`, typed, still runs the older install:
    ([(path, how)], [(path, why it could not be told)]). Looked at:
    PATH, the launchers' folder and ~/.local/bin: a link into the
    folder, a file of the folder itself (its venv/bin on PATH), a
    script that names it (`_needles`; the first SCRIPT_READ bytes are
    read: a longer one that does not name it there, and one that cannot
    be read, cannot be told)."""
    env = os.environ if env is None else env
    real = os.path.realpath(old)
    home = os.path.realpath(env.get("HOME") or str(Path.home()))
    needles = _needles(old, env)
    hits: List[Tuple[str, str]] = []
    unknown: List[Tuple[str, str]] = []
    folders = [str(vs.launcher_dir(env)),
               os.path.join(env.get("HOME") or home, ".local", "bin"),
               *vs.path_entries(env)]
    for folder in dict.fromkeys(f for f in folders if os.path.isabs(f)):
        for name in ("tjs", "taxjson"):
            exe = os.path.join(folder, name)
            if not os.path.lexists(exe):
                continue
            target = os.path.realpath(exe)
            if _within(target, real):
                hits.append((exe, "leads into it" if os.path.islink(exe)
                             else "is its own program"))
            elif os.path.isfile(target):
                names, why = _names_it(target, needles)
                if names:
                    hits.append((exe, "is a script that names it"))
                elif names is None:
                    unknown.append((exe, why))
    return hits, unknown


def reached_by(old: Path, env: Optional[Mapping[str, str]] = None
               ) -> List[str]:
    """Why the folder is not removed now, one line each: a `tjs` that
    still runs it (`still_run_by`) or of which that cannot be told, the
    manager's pointer, a process started from its venv or standing in
    it."""
    env = os.environ if env is None else env
    real = os.path.realpath(old)
    out: List[str] = []
    hits, unknown = still_run_by(old, env)
    for exe, how in hits:
        folder = os.path.dirname(exe)
        if how == "is its own program" or _within(
                os.path.realpath(folder), real):
            out.append(f"{exe} {how}: take {folder} off PATH")
        else:
            out.append(f"{exe} {how}: remove or change that file, or put "
                       f"the launcher there (TAXJSON_BIN={folder} tjs "
                       f"upgrade)")
    for exe, why in unknown:
        out.append(f"whether {exe} runs the older install could not be "
                   f"told ({why}): look at it yourself, then take "
                   f"{os.path.dirname(exe)} off PATH for this one command")
    mgr = vs.manager(env)
    if mgr.get("path") and _within(os.path.realpath(mgr["path"]), real):
        out.append("its tjs runs the version commands for every copy (no "
                   "installed release has them): tjs upgrade once one has")
    out += _processes(real, [n for n in _needles(old, env)
                             if n.startswith("/")])
    return out


def _processes(real: str, named: List[str]) -> List[str]:
    """Processes started from the folder's venv (`ps`), or standing in
    the folder (this command's own, and /proc where there is one)."""
    out: List[str] = []
    me = os.getpid()
    try:
        r = subprocess.run(["ps", "-e", "-o", "pid=", "-o", "args="],
                           capture_output=True, text=True, timeout=GIT_LIMIT,
                           stdin=subprocess.DEVNULL,
                           env={"PATH": os.environ.get("PATH", ""),
                                "LC_ALL": "C"})
        lines = r.stdout.splitlines() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        lines = None
    if lines is None:
        return ["`ps` could not say whether a program of it is running"]
    for line in lines:
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit() and int(pid) != me and any(
                n + "venv/" in args for n in named):
            out.append(f"a program of it is running (process {pid}): let "
                       f"it finish")
    if _within(os.path.realpath("."), real):
        return out + ["this shell's working folder is inside it: cd out "
                      "of it"]
    for pid in _proc_pids():
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if _within(cwd, real):
            out.append(f"process {pid}'s working folder is inside it "
                       f"({cwd}): cd out of it")
            break
    return out


def _proc_pids() -> List[str]:
    try:
        return [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return []


def cwd_checked() -> bool:
    """Other processes' working folders can be looked at here (/proc)."""
    return os.path.isdir(f"/proc/{os.getpid()}")


def versions_line(old: Optional[str], default_state: str,
                  env: Optional[Mapping[str, str]] = None) -> List[str]:
    """The lines of `tjs versions` about the older install's place: a
    removal that was stopped (`leftovers`); and of a folder there: not
    converted yet (no default is set); not an older install of taxjson
    at all (not_one: no command removes it); still run by a `tjs`
    typed, or that cannot be told (still_run_by, the one detector); or
    left by the conversion (it always is), with the line that removes
    it."""
    env = os.environ if env is None else env
    out: List[str] = []
    try:
        ours, back, _others = leftovers(Path(os.path.realpath(place(env))))
    except vs.VersionsError:
        ours, back = [], []
    for aside in ours:
        out.append(f"a removal of the older install was stopped before it "
                   f"finished ({aside}): {vs.OLD_REMOVE} finishes it")
    for aside in back:
        out.append(f"a removal of the older install was stopped before it "
                   f"deleted anything ({aside}): {vs.OLD_REMOVE} puts it "
                   f"back at its place")
    if not old:
        return out
    if default_state == "unset":
        return out + [
            f"an install of the layout before the copies is at {old}: "
            f"`tjs upgrade` converts it (it builds its release as a "
            f"copy and makes that the default; the folder itself is "
            f"left, untouched)"]
    real = Path(os.path.realpath(old))
    why = not_one(real, env)
    if why:
        return out + [
            f"{old} has a venv/ but is not taken for an older install "
            f"of taxjson ({why}): {vs.OLD_REMOVE} does not remove it"]
    hits, unknown = still_run_by(real, env)
    if hits:
        still = hits[0][0]
        return out + [
            f"an older install is still at {old}, and {still} STILL "
            f"runs it, not the default ({hits[0][1]}): remove or "
            f"change that file, or take its folder off PATH"]
    if unknown:
        return out + [
            f"an older install is still at {old}; whether {unknown[0][0]} "
            f"runs it could not be told ({unknown[0][1]})"]
    return out + [
        f"an older install is still at {old}: `tjs` does not run it, "
        f"and it is not needed any more. To remove it: {vs.OLD_REMOVE} "
        f"(it checks the folder, shows what is in it, then asks)"]


# ------------------------------------------------------------------ the look
def _kind(mode: int) -> str:
    return ("a pipe" if stat.S_ISFIFO(mode) else
            "a socket" if stat.S_ISSOCK(mode) else
            "a device" if stat.S_ISCHR(mode) or stat.S_ISBLK(mode) else
            "a special file")


def _walk(top: Path) -> Tuple[List[Tuple[str, int]], List[str], int]:
    """Every entry under `top` that is no directory, as (path relative
    to it, its mode), never following a link and never opening a file;
    the directories that cannot be read; the bytes in all."""
    files: List[Tuple[str, int]] = []
    unread: List[str] = []
    size = 0
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            with os.scandir(top / rel if rel else top) as it:
                entries = list(it)
        except OSError:
            unread.append(rel or ".")
            continue
        for e in entries:
            path = f"{rel}/{e.name}" if rel else e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                unread.append(path)
                continue
            size += st.st_size
            if stat.S_ISDIR(st.st_mode):
                stack.append(path)
            else:
                files.append((path, st.st_mode))
    return files, unread, size


def _pat(pattern: str) -> "re.Pattern[str]":
    """A shell pattern whose `*` and `?` never cross a `/`."""
    return re.compile("".join(
        "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        for c in pattern) + r"\Z")


_VENV_OWN = tuple(_pat(p) for p in (
    "pyvenv.cfg", "bin/python*", "bin/activate*", "bin/Activate.ps1",
    "bin/pip*", "lib64", "pip-install.log", ".locks-from-main/*",
    ".gitignore", "lib/python*/site-packages/*.dist-info/RECORD",
    "lib/python*/site-packages/*.dist-info/INSTALLER",
    "lib/python*/site-packages/*.dist-info/REQUESTED",
    "lib/python*/site-packages/*.dist-info/direct_url.json",
    "lib/python*/site-packages/__editable__*",
    "lib/python*/site-packages/*.pth",
    "lib/python*/site-packages/*.egg-link",
    "lib/python*/site-packages/_distutils_hack/*"))
_RECORD = _pat("lib/python*/site-packages/*.dist-info/RECORD")


def _venv_made(venv: Path, files: Iterable[str]
               ) -> Tuple[Optional[Set[str]], int]:
    """(the paths under venv/ that Python, pip or an installed package
    made, by each package's own list, site-packages/*.dist-info/RECORD;
    how many such lists were read). None when the venv has no such list
    at all (nothing can be told)."""
    import csv
    made: Set[str] = set()
    names = list(files)
    records = [n for n in names if _RECORD.match(n)]
    if not records:
        return None, 0
    listed: Set[str] = set()
    for rec in records:
        site = rec.rsplit("/", 2)[0]
        try:
            if not _regular(venv / rec) or \
                    (venv / rec).stat().st_size > 8 << 20:
                continue
            with open(venv / rec, newline="", encoding="utf-8",
                      errors="replace") as f:
                for row in csv.reader(f):
                    if row:
                        listed.add(os.path.normpath(f"{site}/{row[0]}"))
        except (OSError, csv.Error):
            continue
    for n in names:
        if n in listed or any(p.match(n) for p in _VENV_OWN):
            made.add(n)
        elif n.endswith(".pyc") and "/__pycache__/" in f"/{n}":
            # (the compiled file of a listed source, beside it)
            src = n.rsplit("/__pycache__/", 1)
            stem = src[1].split(".", 1)[0]
            if f"{src[0]}/{stem}.py" in listed:
                made.add(n)
    return made, len(records)


def _repo_found(old: Path) -> Tuple[List[str], List[str]]:
    """(what the folder's repository holds that an installer's checkout
    never does: commits of its own, stashes, a git operation under way,
    a linked work tree; what else is in its .git)."""
    first: List[str] = []
    found: List[str] = []
    git = old / ".git"
    # (what any ref, the reflogs, HEAD or ORIG_HEAD reach and no branch
    # of origin, as last fetched, does)
    heads = ["HEAD"] + (["ORIG_HEAD"] if (git / "ORIG_HEAD").is_file()
                        and _git(old, "rev-parse", "-q", "--verify",
                                 "ORIG_HEAD^{commit}") else [])
    count = _git(old, "rev-list", "--count", "--all", "--reflog", *heads,
                 "--not", "--remotes=origin")
    if count is None:
        first.append("git could not say whether its repository holds "
                     "commits of its own")
    elif count.strip() not in ("", "0"):
        first.append(f"{count.strip()} commit(s) in its repository that no "
                     f"branch of the repository had at this folder's last "
                     f"fetch (a branch, a tag, a stash or a reflog entry "
                     f"made here; or history withdrawn since)")
    stashes = _git(old, "stash", "list")
    if stashes and stashes.strip():
        first.append(f"{len(stashes.splitlines())} stash(es) (git stash "
                     f"list)")
    marked = [ln[2:] for ln in (_git(old, "ls-files", "-v") or "").splitlines()
              if ln[:1] and ln[:1] != "H"]
    for name in marked:
        found.append(f"marked so that git shows no change to it "
                     f"(assume-unchanged or skip-worktree): {shown(name)}")
    try:
        top = sorted(os.listdir(git))
        hooks = sorted(os.listdir(git / "hooks")) \
            if (git / "hooks").is_dir() else []
        trees = sorted(os.listdir(git / "worktrees")) \
            if (git / "worktrees").is_dir() else []
    except OSError:
        found.append("its .git could not be read")
        return first, found
    found += [f"in its .git, not made by git: {shown(n)}" for n in top
              if n not in _GIT_NAMES]
    first += [f"a git operation is under way (.git/{n})" for n in top
              if n in _UNDER_WAY]
    found += [f"a git hook: .git/hooks/{shown(n)}" for n in hooks
              if not n.endswith(".sample")]
    if trees:
        first.append(f"{len(trees)} work tree(s) linked to it (they stop "
                     f"working): git worktree list")
    if (git / "objects" / "info" / "alternates").exists():
        found.append("it borrows objects from another repository")
    return first, found


def look(old: Path) -> Dict[str, Any]:
    """What the folder is and holds: {dir, bytes, files, release, found,
    unsure, notes, compared, paths}. `found`: lines naming what is there
    beside the release's own files and what the installer and Python
    make; `unsure`: what an installer's checkout never holds (commits
    of its own, a stash, a git operation under way, a linked work
    tree: the first of `found`) and everything in `notes` (with any of
    these the removal is confirmed on a terminal, --yes or not);
    `uncompared`: git could not list the release's files, so nothing
    outside venv/ was compared; `notes`: what could not be looked at;
    `compared`: what was compared, in numbers; `paths`: every entry seen
    (the removal checks nothing appeared since). Information for the
    user's decision, not a proof: it never opens a special file (named
    by its kind), never follows a link, and stops a git call after
    GIT_LIMIT seconds."""
    old = Path(old)
    files, unread, size = _walk(old)
    first: List[str] = []
    found: List[str] = []
    notes = [f"could not be read: {shown(u)}" for u in unread]
    is_repo = (old / ".git").is_dir() and not (old / ".git").is_symlink()
    release = None
    tracked: Optional[Set[str]] = None
    changed_n: Optional[int] = None
    if is_repo:
        tag = _git(old, "describe", "--tags", "--exact-match", "HEAD")
        release = (tag or "").strip() or None
        listed = _git(old, "ls-files", "-z")
        if listed is None:
            notes.append("git could not list the release's files: the "
                         "files outside venv/ were not compared")
        else:
            tracked = set(listed.split("\0")) - {""}
        changed = _git(old, "status", "--porcelain", "-z",
                       "--untracked-files=no")
        if changed is None:
            notes.append("git could not say which of the release's files "
                         "are changed")
        else:
            rows = [c[3:] for c in changed.split("\0") if c[3:]]
            changed_n = len(rows)
            found += [f"changed since the release: {shown(c)}" for c in rows]
        first, more = _repo_found(old)
        found += more
    else:
        notes.append("it is no git checkout (no .git of its own): its "
                     "files could not be told from a release's")
    venv_names = [p[len("venv/"):] for p, _m in files
                  if p.startswith("venv/")]
    made, lists = _venv_made(old / "venv", venv_names)
    if made is None:
        notes.append("its venv/ has no list of installed packages: what "
                     "is in it could not be told")
    others = 0
    caches: List[str] = []
    for path, mode in sorted(files):
        if path.startswith(".git/") or path in (MARK,):
            continue
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            found.append(f"{_kind(mode)}: {shown(path)}")
        elif path.startswith("venv/"):
            if made is not None and path[len("venv/"):] not in made:
                found.append(f"in its venv, not a package's file: "
                             f"{shown(path)}")
        elif tracked is not None and path not in tracked:
            others += 1
            parts = path.split("/")
            if (len(parts) >= 2 and parts[-2] == "__pycache__"
                    and path.endswith(".pyc")):
                continue
            if (len(parts) >= 2 and parts[-2].endswith(".egg-info")
                    and parts[-1] in _EGG_FILES):
                continue
            # (a cache's files after everything else: the lines shown
            # are the first)
            (caches if _cache(parts) else found).append(
                f"not a file of the release: {shown(path)}")
    found += caches
    compared = (
        (f"{len(tracked)} files of the release against git"
         + (f" ({changed_n} changed)" if changed_n is not None else "")
         + f", {others} other files outside venv/"
         if tracked is not None else "no file against a release")
        + (f"; {len(venv_names)} files of venv/ against {lists} package "
           f"list(s)" if made is not None else
           f"; {len(venv_names)} files of venv/ against nothing"))
    return {"dir": str(old), "bytes": size, "files": len(files),
            "release": release, "found": first + found, "notes": notes,
            # (what was not looked at may hold anything: unsure too)
            "unsure": first + notes, "uncompared": tracked is None,
            "compared": compared,
            "paths": frozenset(p for p, _m in files)}


def _cache(parts: List[str]) -> bool:
    """A path of a cache: a folder named *_cache or __pycache__, an
    .egg-info folder, a compiled file."""
    return (parts[-1].endswith(".pyc") or any(
        q == "__pycache__" or q.endswith("_cache") or q.endswith(".egg-info")
        for q in parts[:-1]))


def _size(n: int) -> str:
    size = float(n)
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    return f"{n} bytes"


def _wrapped(text: str, first: str, rest: str) -> List[str]:
    return textwrap.wrap(text, WIDTH, initial_indent=first,
                         subsequent_indent=rest, break_long_words=False,
                         break_on_hyphens=False) or [first]


def said(info: Mapping[str, Any]) -> List[str]:
    """The look, as the page shown before the question: what the folder
    is, what was compared, what was found (never a verdict), what could
    not be looked at, and what the look cannot see."""
    lines = ["The older install:", f"  {shown(info['dir'])}"]
    lines += _wrapped(
        f"about {_size(info['bytes'])} in {info['files']} files; its "
        f"checkout is " + (f"at the tag {info['release']}"
                           if info["release"] else "at no release tag"),
        "  ", "  ")
    lines += _wrapped(f"Compared: {info['compared']}.", "  ", "    ")
    found = list(info["found"])
    if found:
        lines.append(f"  Found beside the release's own files and what the "
                     f"installer and Python make ({len(found)}):")
        for f in found[:SHOWN]:
            lines += _wrapped(f, "    ", "      ")
        if len(found) > SHOWN:
            lines.append(f"    ... and {len(found) - SHOWN} more")
    elif info.get("uncompared"):
        lines += _wrapped(
            "The files outside venv/ could NOT be compared with a release "
            "(git could not list the release's files): what the folder "
            "holds beside them is not known.", "  ", "    ")
    else:
        lines += _wrapped(
            "Among what was compared, nothing was found beside the "
            "release's own files and what the installer and Python make.",
            "  ", "    ")
    notes = list(info["notes"])
    if notes:
        lines.append(f"  Not looked at ({len(notes)}):")
        for n in notes[:SHOWN]:
            lines += _wrapped(n, "    ", "      ")
        if len(notes) > SHOWN:
            lines.append(f"    ... and {len(notes) - SHOWN} more")
    if not cwd_checked():
        lines += _wrapped("Whether another shell stands in the folder could "
                          "not be checked on this system.", "  ", "    ")
    lines += _wrapped(UNSEEN, "  ", "    ")
    return lines


# --------------------------------------------------------------- the removal
CHECKING = "listing it again: nothing is deleted yet"


def _mark_text(real: Path, checking: bool = False) -> str:
    return f"{SIGN}\nfrom {real}\n" + (f"{CHECKING}\n" if checking else "")


def _marked(folder: Path, real: Path, checking: bool = False) -> bool:
    """`folder` carries this command's mark for the removal of `real`:
    the whole file, exactly (`checking`: the mark of a removal that had
    not begun to delete)."""
    mark = folder / MARK
    try:
        if folder.is_symlink() or not folder.is_dir() or not _regular(mark) \
                or mark.stat().st_size > 8192:
            return False
        with open(mark, encoding="utf-8", errors="replace") as f:
            return f.read() == _mark_text(real, checking)
    except OSError:
        return False


def leftovers(real: Path) -> Tuple[List[Path], List[Path], List[Path]]:
    """Beside the older install's real place: (the folders a removal of
    THAT folder left, to be finished: at one of the names this command
    makes, carrying its mark for that folder, or empty at such a name:
    the mark is the last thing removed; those of a removal stopped
    before it deleted anything (the mark says so), to be put back;
    anything else at a name that begins so, which is nobody's to
    touch)."""
    ours: List[Path] = []
    back: List[Path] = []
    others: List[Path] = []
    try:
        names = sorted(os.listdir(real.parent))
    except OSError:
        return ours, back, others
    for name in names:
        if not name.startswith(ASIDE):
            continue
        p = real.parent / name
        exact = _ASIDE_RE.match(name) is not None
        try:
            hollow = (exact and not p.is_symlink() and p.is_dir()
                      and not os.listdir(p))
        except OSError:
            hollow = False
        if exact and (hollow or _marked(p, real)):
            ours.append(p)
        elif exact and _marked(p, real, checking=True):
            back.append(p)
        else:
            others.append(p)
    return ours, back, others


def put_back(aside: Path, real: Path) -> bool:
    """A folder moved aside and not begun to be deleted goes back to its
    place (then its mark goes: a mark in a folder at its place harms
    nothing). False when the place is taken or the rename fails."""
    if os.path.lexists(real):
        return False
    try:
        os.rename(aside, real)
    except OSError:
        return False
    try:
        os.unlink(real / MARK)
    except OSError:
        pass
    return True


def _usable(name: str, fd: int, mode: int) -> None:
    """Give a directory its owner's rwx before it is opened, never
    through a link: by the entry itself where chmod can (macOS, a newer
    Linux), else by a path-only descriptor of it (Linux)."""
    want = stat.S_IMODE(mode) | 0o700
    try:
        os.chmod(name, want, dir_fd=fd, follow_symlinks=False)
        return
    except (NotImplementedError, OSError):
        pass
    o_path = getattr(os, "O_PATH", None)
    if o_path is None:
        return
    try:
        p = os.open(name, o_path | os.O_NOFOLLOW, dir_fd=fd)
    except OSError:
        return
    try:
        if stat.S_ISDIR(os.fstat(p).st_mode):
            os.chmod(f"/proc/self/fd/{p}", want)
    except OSError:
        pass
    finally:
        os.close(p)


def empty(folder: Path) -> List[str]:
    """Remove a folder this command renamed aside: bottom up, without
    recursion, through directory descriptors (a folder swapped for a
    link under it is never followed), never entering another file
    system (a mount point inside is left), giving only directories
    their owner's rwx (one of mode 000 is opened so); the mark last. Returns what could not be removed (path
    and why): nothing when it is gone."""
    left: List[str] = []
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        top = os.open(folder, flags)
    except OSError as e:
        return [f"{folder} ({e.strerror})"]
    dev = os.fstat(top).st_dev
    # (directory descriptor, its path for messages, its name in the
    # parent, the names still to do, clean so far)
    stack: List[List[Any]] = []

    def enter(fd: int, path: str, name: str) -> None:
        st = os.fstat(fd)
        if st.st_mode & 0o700 != 0o700:
            try:
                os.fchmod(fd, stat.S_IMODE(st.st_mode) | 0o700)
            except OSError:
                pass
        try:
            names = [n for n in os.listdir(fd)
                     if not (not stack and n == MARK)]
        except OSError as e:
            left.append(f"{path} ({e.strerror})")
            names = []
            stack.append([fd, path, name, names, False])
            return
        stack.append([fd, path, name, names, True])

    enter(top, str(folder), "")
    while stack:
        fd, path, name, names, clean = stack[-1]
        if names:
            n = names.pop()
            child = f"{path}/{n}"
            try:
                st = os.lstat(n, dir_fd=fd)
                if stat.S_ISDIR(st.st_mode):
                    if st.st_dev != dev:
                        left.append(f"{child} (another file system: not "
                                    f"entered)")
                        stack[-1][4] = False
                        continue
                    if st.st_mode & 0o700 != 0o700:
                        _usable(n, fd, st.st_mode)
                    enter(os.open(n, flags, dir_fd=fd), child, n)
                else:
                    os.unlink(n, dir_fd=fd)
            except OSError as e:
                left.append(f"{child} ({e.strerror})")
                stack[-1][4] = False
            continue
        stack.pop()
        os.close(fd)
        if not stack:
            if not clean:
                return left
            break
        if clean:
            try:
                os.rmdir(name, dir_fd=stack[-1][0])
            except OSError as e:
                left.append(f"{path} ({e.strerror})")
                stack[-1][4] = False
        else:
            stack[-1][4] = False
    try:
        try:
            os.unlink(folder / MARK)
        except FileNotFoundError:
            pass
        os.rmdir(folder)
    except OSError as e:
        return left + [f"{folder} ({e.strerror})"]
    return left


def remove(old: Path, seen: Optional[Iterable[str]] = None) -> List[str]:
    """Remove the older install's folder (its real path): marked,
    renamed to a free name beside it (so no later command takes a
    half-removed folder for an install), listed again (the mark says
    until then that nothing is deleted yet), then emptied (`empty`). `seen`: the entries the look showed: anything in the
    folder that is not among them appeared since; the folder is then
    renamed back and nothing is removed (a VersionsError, as when
    nothing could be touched). Returns what could not be removed."""
    real = Path(os.path.realpath(old))
    if os.path.ismount(real):
        raise vs.VersionsError(
            f"{real} is a mount point: not removed",
            "Nothing was touched. Unmount it, or remove what is in it "
            "yourself.")
    aside = real.parent / ASIDE
    n = 0
    while os.path.lexists(aside):
        n += 1
        aside = real.parent / f"{ASIDE}.{n}"
    try:
        sw.write_atomic(real / MARK, _mark_text(real, seen is not None))
        os.rename(real, aside)
    except OSError as e:
        try:
            os.unlink(real / MARK)
        except OSError:
            pass
        raise vs.VersionsError(
            f"the older install could not be moved aside ({e.strerror}): "
            f"{real}",
            f"Nothing was removed. This command must be able to write in "
            f"the folder and beside it: chmod u+w {real} {real.parent}, "
            f"then run it again.", code=EXIT_FAILURE) from None
    if seen is not None:
        # (until the listing agrees the mark says that nothing is
        # deleted yet: a run stopped here is put back by the next)
        known = set(seen) | {MARK}
        new = sorted(p for p, _m in _walk(aside)[0] if p not in known)
        if new:
            if not put_back(aside, real):
                raise vs.VersionsError(
                    f"files appeared in the older install after it was "
                    f"shown, and it could not be put back: it is at "
                    f"{aside}", *[shown(p) for p in new[:SHOWN]],
                    "Nothing was deleted. Run the command again: it puts "
                    "it back.", code=EXIT_FAILURE)
            raise vs.VersionsError(
                f"{len(new)} file(s) appeared in the older install after "
                f"it was shown: not removed",
                *[shown(p) for p in new[:SHOWN]],
                "Nothing was deleted. Run the command again: it shows "
                "them.")
        sw.write_atomic(aside / MARK, _mark_text(real))
    return empty(aside)
