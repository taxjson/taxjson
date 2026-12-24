"""Release channels — where `stable`, `beta` and `latest` point, and what
this machine runs (`tjs channels`; the release verb `promote` finds the
development checkout here too).

The model (docs/releasing.md):

- a `vX.Y.Z` tag is a release, and tagging (scripts/release.sh) makes it
  `latest` — the newest such tag — and nothing more;
- `stable` and `beta` name a release in `channels.json` on `main`; they
  move only when scripts/promote.sh says so (a one-line commit, never a
  new tag);
- the installer (`tjs upgrade`) resolves stable (the default) | beta |
  latest, builds that release as a copy in the versions folder, makes
  it the default and remembers the channel in ~/.config/taxjson/channel.

`tjs channels` reads the development checkout when there is one
(TAXJSON_DEV_DIR, or the checkout this package is an editable install
of), after one `git fetch` of its remote; else the versions folder's
mirror of the repository (`mirror`), read again by the installer; else,
on a machine that still has only an install of the layout before the
copies, that install's checkout (the "production copy": prod_dir).
Offline (or TAXJSON_OFFLINE=1) it says so and shows what is known.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

CHANNELS_FILE = "channels.json"
# The maintainer's clone reads the public repo through this remote (its
# origin is the private dev repo; docs/releasing.md).
PUBLIC_REMOTE = "public"
# A side-by-side copy (`tjs install vX.Y.Z`, lib/versions; install.sh
# PIN_MARK, BUILD_MARK): its folder holds PINNED_MARKER naming the one
# release it is, written last; BUILDING_MARKER while it is built. The
# installer never upgrades a folder that holds one, and such a checkout
# is no development checkout.
PINNED_MARKER = ".taxjson-pinned"
BUILDING_MARKER = ".taxjson-building"
NAMED = ("stable", "beta")             # named in channels.json
CHANNELS = NAMED + ("latest",)         # latest = the newest release tag
DEFAULT_LIMIT = 20
# A release is exactly vX.Y.Z (scripts/release.sh makes nothing else, and
# the installer never ships another shape of tag).
# \Z, not $: `$` also matches before a trailing newline, so "v1.2.3\n"
# passed as a release tag (security review I1). ASCII digits only, as
# install.sh VTAG and the shim's `expr` read them: \d alone also takes
# other scripts' digits (TJ-5632).
TAG_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)\Z", re.ASCII)
# channels.json as the installer reads it (install.sh `named`; the release
# scripts' `channels_ok`): a JSON object of "stable" / "beta" naming vX.Y.Z
# releases, JSON's whitespace between, nothing else. A JSON reader also
# takes an escape (`"st\u0061ble"`), which the installer refuses (TJ-5726;
# tests/features/install/test_versions_folder_rules_agree.py CHANNEL_ROWS).
_WS = r"[ \t\r\n]*"
_MEMBER = rf'"(?:stable|beta)"{_WS}:{_WS}"v[0-9]+\.[0-9]+\.[0-9]+"'
INSTALLER_FORM = re.compile(
    rf"{_WS}\{{{_WS}(?:{_MEMBER}(?:{_WS},{_WS}{_MEMBER})*)?{_WS}\}}{_WS}\Z")


class ChannelsError(ValueError):
    """A channels.json that does not parse, or no checkout to read."""


def parse_channels(text: str, where: str = CHANNELS_FILE) -> Dict[str, str]:
    """{"stable": "vX.Y.Z", "beta": "vX.Y.Z"} from channels.json's text.
    A channel may be absent (the installer then takes the newest
    release); anything else — not JSON, not an object, an unknown
    channel (`latest` included: it is always the newest tag), a value
    that is not a vX.Y.Z release, an escape the installer does not read
    (INSTALLER_FORM) — is refused, naming `where`."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ChannelsError(f"{where} is not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise ChannelsError(
            f'{where} must be a JSON object like {{"stable": "v1.2.3", '
            f'"beta": "v1.2.3"}}')
    unknown = sorted(str(k) for k in data if k not in NAMED)
    if unknown:
        extra = (" (latest is always the newest release tag; it is never "
                 "named)" if "latest" in unknown else "")
        raise ChannelsError(f"{where}: unknown channel "
                            f"{', '.join(map(repr, unknown))} — only "
                            f"stable and beta are named{extra}")
    out: Dict[str, str] = {}
    for ch in NAMED:
        if ch not in data:
            continue
        v = data[ch]
        if not isinstance(v, str) or not TAG_RE.match(v):
            raise ChannelsError(f"{where}: {ch} must name a release like "
                                f"\"v1.2.3\" (got {v!r})")
        out[ch] = v
    if not INSTALLER_FORM.match(text):
        raise ChannelsError(_not_installer_form(text, where))
    return out


def _not_installer_form(text: str, where: str) -> str:
    """Why `text`, which parses and names only releases, is not in the
    installer's form (INSTALLER_FORM): a channel named twice whose earlier
    value is no release (a JSON reader keeps the last value, the installer
    reads every one), else an escape in a name or a release."""
    pairs = json.loads(text, object_pairs_hook=lambda p: p)
    for key, value in pairs:
        if not (isinstance(value, str) and TAG_RE.match(value)):
            return (f"{where}: {key} is named twice, and once as {value!r}, "
                    f"which is no release like \"v1.2.3\": the installer "
                    f"refuses the file (a JSON reader keeps the last value)")
    return (f"{where} is not written as the installer reads it (an escape "
            f"such as \\u0076, which a JSON reader takes and the installer "
            f"refuses): write it plainly, like {{\"stable\": \"v1.2.3\", "
            f"\"beta\": \"v1.2.3\"}}")


def version_key(tag: str) -> Tuple[int, int, int]:
    m = TAG_RE.match(tag)
    if not m:
        raise ValueError(f"not a release tag: {tag!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def beta_behind_stable(chans: Mapping[str, str]) -> Optional[str]:
    """Why these channels (parse_channels' result) break the order rule,
    or None. Beta is never older than stable, in version order (v0.30.1 <
    v3.3.0 < v4.0.10); a channel left out names nothing to compare (the
    installer takes the newest release for it). scripts/check-consistency.sh
    refuses what this names."""
    stable, beta = chans.get("stable"), chans.get("beta")
    if stable is None or beta is None:
        return None
    if version_key(beta) >= version_key(stable):
        return None
    return (f"beta ({beta}) is older than stable ({stable}) — beta is never "
            f"older than stable: promote beta to {stable} or newer "
            f"(scripts/promote.sh {stable} beta), or roll stable back")


def release_tags(names) -> List[str]:
    """The release tags among `names`, newest first: by their numbers, a
    tie (v1.2.0, v1.02.0) by their text, as install.sh `LC_ALL=C sort -V`
    and the shim's keyed sort order them (TJ-5632)."""
    return sorted({n for n in names if TAG_RE.match(n)},
                  key=lambda t: (version_key(t), t), reverse=True)


def one_line(path: Path) -> Optional[str]:
    """The text of `path` (a regular file, never a link) when it is
    exactly one line and its newline, with no control character and no
    space at either end: None with no such file; "" for one in any other
    shape, or one that cannot be read (damaged, not absent). The versions
    folder's pointer files and a copy's marker are read by this one rule:
    install.sh `line_at`, the shim's and the launcher's `line_of` (TJ-5632;
    tests/features/install/test_versions_folder_rules_agree.py)."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
    except OSError:
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    # (bytes that are no UTF-8 are no control characters: a path's)
    text = raw.decode("utf-8", errors="surrogateescape")
    if not text.endswith("\n"):
        return ""
    body = text[:-1]
    if (not body or body != body.strip(" ")
            or any(ord(c) < 32 or ord(c) == 127 for c in body)):
        return ""
    return body


# ------------------------------------------------------------------ git
def _git(repo: Path, *args: str, timeout: float = 60
         ) -> subprocess.CompletedProcess:
    # Hooks and fsmonitor off, no prompts, no optional locks: these are
    # read-only looks (and one fetch) at a checkout.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    # (a bare repository, the releases mirror, is named with --git-dir:
    # `safe.bareRepository=explicit` refuses it by -C)
    where = (["--git-dir", str(repo)]
             if (repo / "HEAD").is_file() and not (repo / ".git").exists()
             else ["-C", str(repo)])
    # (a byte that does not decode is read as U+FFFD, never a crash: a
    # damaged channels.json is then refused by parse_channels, TJ-5726)
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
         *where, *args],
        capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
        timeout=timeout, env=env)


def _git_out(repo: Path, *args: str) -> Optional[str]:
    try:
        r = _git(repo, *args)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def is_checkout(path: Path) -> bool:
    """A git checkout (a worktree's .git is a file)."""
    return (path / ".git").exists()


def fetch(repo: Path, env: Optional[Mapping[str, str]] = None,
          timeout: float = 30) -> Tuple[bool, str]:
    """`git fetch --tags origin refs/heads/main` in `repo`, then the main of its
    `public` remote when it has one (the maintainer's clone: origin is the
    private dev repo; never the public repo's tags, which the publisher
    made and which would clash with the dev repo's): (True, "") when it
    worked, else (False, why). TAXJSON_OFFLINE=1 skips it."""
    from taxjson.lib.offline import offline_enabled
    if offline_enabled(env):
        return False, "TAXJSON_OFFLINE is set"
    # (the branch by its full name: `main` alone fetches a TAG of that
    # name where the remote has one)
    runs = [("fetch", "--quiet", "--tags", "--force", "origin",
             "refs/heads/main")]
    if _git_out(repo, "remote", "get-url", PUBLIC_REMOTE) is not None:
        runs.append(("fetch", "--quiet", "--no-tags", PUBLIC_REMOTE,
                     "refs/heads/main"))
    for args in runs:
        try:
            r = _git(repo, *args, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, f"git fetch timed out after {timeout:.0f}s"
        except OSError as e:
            return False, f"git could not run ({e})"
        if r.returncode != 0:
            lines = [x for x in (r.stderr or "").splitlines() if x.strip()]
            return False, (lines[-1].strip() if lines else
                           f"git fetch exited {r.returncode}")
    return True, ""


def read_channels(repo: Path) -> Tuple[Dict[str, str], Optional[str]]:
    """channels.json as installers read it: the public repo's main (the
    `public` remote of the maintainer's clone, else origin/main: a clone
    of the public repo), else the local main's, else the working tree's.
    Returns (channels, where) — ({}, None) when no version of the file
    exists."""
    # (by full ref names: a tag named main or origin/main on the remote
    # is never read in the branch's place)
    for full, ref in ((f"refs/remotes/{PUBLIC_REMOTE}/main",
                       f"{PUBLIC_REMOTE}/main"),
                      ("refs/remotes/origin/main", "origin/main"),
                      ("refs/heads/main", "main")):
        # (the ref must be there by exactly that name: git would else
        # answer for a tag whose name ends so)
        if _git_out(repo, "show-ref", "--verify", "--quiet", full) is None:
            continue
        text = _git_out(repo, "show", f"{full}:{CHANNELS_FILE}")
        if text is not None:
            where = f"{CHANNELS_FILE} on {ref}"
            return parse_channels(text, where), where
    path = repo / CHANNELS_FILE
    if path.is_file():
        return parse_channels(path.read_text(encoding="utf-8", errors="replace"),
                              str(path)), str(path)
    return {}, None


# ------------------------------------------------------- where things are
def prod_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """This machine's production copy: the installer's checkout."""
    env = os.environ if env is None else env
    d = env.get("TAXJSON_PROD_DIR")
    return (Path(d).expanduser() if d
            else Path.home() / ".local" / "share" / "taxjson")


def channel_file() -> Path:
    """Where the installer remembers this machine's channel."""
    from taxjson.lib.project_layout import user_config_dir
    return user_config_dir() / "channel"


def remembered_channel() -> Optional[str]:
    try:
        v = channel_file().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return v or None


def _package_checkout() -> Optional[Path]:
    """The git checkout this package runs from (an editable install of a
    clone), or None (an installed wheel)."""
    root = Path(__file__).resolve().parents[3]
    if (is_checkout(root) and (root / "pyproject.toml").is_file()
            and (root / "src" / "taxjson").is_dir()):
        return root
    return None


def running_build() -> Dict[str, Any]:
    """What this taxjson is, for a record that outlives it (a filed-year
    lock: backlog TJ-0341): the installed version and, when it runs from
    a git checkout (the installer's clone and a dev clone are editable
    installs), its commit, the release tag it is checked out at and
    whether a tracked file was modified. A field it cannot read is None;
    it never raises."""
    try:
        from importlib.metadata import version
        ver: Optional[str] = version("taxjson")
    except Exception:                                   # noqa: BLE001
        ver = None
    out: Dict[str, Any] = {"version": ver, "commit": None,
                           "release": None, "modified": None}
    try:
        root = _package_checkout()
    except OSError:
        root = None
    if root is None:
        return out
    out["commit"] = (_git_out(root, "rev-parse", "--short", "HEAD")
                     or "").strip() or None
    if out["commit"] is None:
        return out
    out["release"] = (_git_out(root, "describe", "--tags", "--exact-match")
                      or "").strip() or None
    st = _git_out(root, "status", "--porcelain", "--untracked-files=no")
    out["modified"] = None if st is None else bool(st.strip())
    return out


def build_label(build: Any) -> Optional[str]:
    """A lock's `taxjson` record as one phrase — `taxjson 0.36.1`, with
    `(commit 81c512b, modified)` for a checkout off a release tag — or
    None when there is none (a lock closed before TJ-0341, or a damaged
    record)."""
    if not isinstance(build, dict) or not isinstance(build.get("version"),
                                                     str):
        return None
    text = f"taxjson {build['version']}"
    commit = build.get("commit")
    if isinstance(commit, str) and commit and not build.get("release"):
        text += f" (commit {commit}"
        text += ", modified)" if build.get("modified") is True else ")"
    elif build.get("modified") is True:
        text += " (modified)"
    return text


def same_build(a: Any, b: Any) -> Optional[bool]:
    """Whether two `running_build` records are the same code: None when
    either has no version; a commit decides when both have one."""
    if (not isinstance(a, dict) or not isinstance(b, dict)
            or not a.get("version") or not b.get("version")):
        return None
    if a.get("commit") and b.get("commit"):
        return (a["commit"] == b["commit"]
                and not a.get("modified") and not b.get("modified"))
    return a["version"] == b["version"]


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def dev_checkout(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """The development checkout — where releases are cut and promoted:
    TAXJSON_DEV_DIR, else the checkout this package is an editable
    install of, unless that is the production copy (the installer's
    clone is an editable install too) or a pinned side-by-side copy
    (`tjs install`: a release's clone too). None when there is none."""
    env = os.environ if env is None else env
    d = env.get("TAXJSON_DEV_DIR")
    if d:
        p = Path(d).expanduser()
        if not is_checkout(p):
            raise ChannelsError(f"TAXJSON_DEV_DIR={d} is not a git checkout "
                                f"of taxjson")
        return p.resolve()
    root = _package_checkout()
    if (root is None or _same(root, prod_dir(env))
            or (root / PINNED_MARKER).exists()):
        return None
    return root


MIRROR_KIND = "releases mirror"
REMOTE_TAGS_FILE = "taxjson-remote-tags"


def _versions_folder(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    d = env.get("TAXJSON_VERSIONS_DIR")
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    return Path(d) if d else home / ".local" / "share" / "taxjson-versions"


def mirror(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """The versions folder's mirror of the repository (install.sh keeps
    it: `<versions folder>/.repo`), when it has been read once."""
    m = _versions_folder(env) / ".repo"
    return m if (m / REMOTE_TAGS_FILE).is_file() else None


def source_checkout(env: Optional[Mapping[str, str]] = None
                    ) -> Tuple[Path, str]:
    """What `channels` reads: (path, kind): the development checkout
    when there is one, else the releases mirror of the versions folder
    (what `tjs upgrade` and `tjs install` read the releases through),
    else an older install's checkout ("production copy")."""
    dev = dev_checkout(env)
    if dev is not None:
        return dev, "development checkout"
    m = mirror(env)
    if m is not None:
        return m, MIRROR_KIND
    prod = prod_dir(env)
    if is_checkout(prod):
        return prod.resolve(), "production copy"
    raise ChannelsError(
        "the releases have not been read on this machine yet, and there "
        "is no development checkout (TAXJSON_DEV_DIR)")


def this_box(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What this machine runs: the default copy (the release the file
    `default` of the versions folder names) and the channel remembered;
    on a machine with no default, an older install's checkout (the
    release tag it is at, None on a branch or absent)."""
    root = _versions_folder(env)
    # (the file and the copy's marker as the launcher reads them: one_line)
    tag = one_line(root / "default") or ""
    if TAG_RE.match(tag):
        copy = root / tag
        ok = (not copy.is_symlink() and one_line(copy / PINNED_MARKER) == tag
              and (copy / "bin" / "tjs").is_file())
        commit = (_git_out(copy, "rev-parse", "--short", "HEAD")
                  or "").strip() if ok else ""
        return {"dir": str(copy), "installed": ok, "release": tag,
                "commit": commit or None, "branch": None,
                "channel": remembered_channel()}
    prod = prod_dir(env)
    out: Dict[str, Any] = {"dir": str(prod), "installed": is_checkout(prod),
                           "release": None, "commit": None, "branch": None,
                           "channel": remembered_channel()}
    if not out["installed"]:
        return out
    tag = (_git_out(prod, "describe", "--tags", "--exact-match") or "").strip()
    out["release"] = tag or None
    out["commit"] = (_git_out(prod, "rev-parse", "--short", "HEAD")
                     or "").strip() or None
    br = (_git_out(prod, "symbolic-ref", "--quiet", "--short", "HEAD")
          or "").strip()
    out["branch"] = br or None
    return out


def _mirror_said(repo: Path) -> Tuple[Optional[str], Optional[set]]:
    """(the day the mirror was last read, the tags the remote had then)."""
    try:
        lines = (repo / REMOTE_TAGS_FILE).read_text(
            encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None, None
    day = lines[0][5:].strip() if lines and lines[0].startswith("read ") \
        else None
    return day, set(lines[1:])


def _tag_rows(repo: Path) -> List[Tuple[str, str, str]]:
    out = _git_out(repo, "for-each-ref", "--sort=-creatordate",
                   "--format=%(refname:short)|%(creatordate:short)|"
                   "%(subject)", "refs/tags/v[0-9]*") or ""
    rows = []
    for line in out.splitlines():
        tag, _, rest = line.partition("|")
        date, _, subject = rest.partition("|")
        if TAG_RE.match(tag):
            rows.append((tag, date, subject))
    rows.sort(key=lambda r: version_key(r[0]), reverse=True)
    return rows


_BOLD = re.compile(r"\*\*(.+?)\*\*")


def headline(repo: Path, tag: str, tag_subject: str = "") -> str:
    """One line saying what a release is: the first entry of its
    CHANGELOG section (its bold title when it has one) and how many more
    there are; else the tag's own message when it says more than
    "taxjson vX.Y.Z"."""
    text = _git_out(repo, "show", f"{tag}:CHANGELOG.md") or ""
    lines = text.splitlines()
    start = next((i for i, x in enumerate(lines)
                  if x.startswith(f"## {tag} ") or x.strip() == f"## {tag}"),
                 None)
    if start is not None:
        entries: List[List[str]] = []
        for x in lines[start + 1:]:
            if x.startswith("## "):
                break
            if x.startswith("- "):
                entries.append([x[2:].strip()])
            elif entries and x.startswith("  ") and x.strip():
                entries[-1].append(x.strip())
        if entries:
            first = " ".join(entries[0])
            m = _BOLD.search(first)
            head = (m.group(1) if m else first).replace("`", "").strip()
            head = head.rstrip(" —-:")
            more = len(entries) - 1
            return head + (f" (+{more} more)" if more else "")
    subj = tag_subject.strip()
    return "" if subj in ("", f"taxjson {tag}", tag) else subj


def status(repo: Path, *, fetch_remote: bool = True,
           limit: Optional[int] = DEFAULT_LIMIT,
           env: Optional[Mapping[str, str]] = None,
           source_kind: str = "",
           read_mirror: Optional[Any] = None) -> Dict[str, Any]:
    """Everything `tjs channels` shows, as data. `read_mirror`: what
    reads the remote into the releases mirror (lib/versions read_mirror:
    the installer, as an install reads it), returning (ok, why)."""
    of_mirror = source_kind == MIRROR_KIND
    if not fetch_remote:
        online, why = False, "--offline"
    elif of_mirror:
        online, why = (read_mirror() if read_mirror is not None else
                       (False, "nothing here reads the remote"))
    else:
        online, why = fetch(repo, env)
    chans, where = read_channels(repo)
    rows = _tag_rows(repo)
    if of_mirror and (
            (_git_out(repo, "rev-parse", "--is-bare-repository") or "").strip()
            != "true"
            or _git_out(repo, "show-ref", "--verify", "--quiet",
                        "refs/heads/main") is None):
        raise ChannelsError(
            f"the releases mirror is damaged ({repo}): remove it (a cache; "
            f"the next `tjs channels` makes it again)")
    if of_mirror:
        # The mirror keeps every tag it ever saw: a release is one the
        # remote had at the last reading. Offline: that reading's day.
        day, there = _mirror_said(repo)
        if there is not None:
            rows = [r for r in rows if r[0] in there]
        if not online:
            why = f"{why}; the releases as read {day or 'earlier'}"
    if why.startswith("offline: "):
        why = why[len("offline: "):]
    known = {r[0] for r in rows}
    latest = rows[0][0] if rows else None
    box = this_box(env)
    pointers = {"stable": chans.get("stable"), "beta": chans.get("beta"),
                "latest": latest}
    problems = []
    for ch in NAMED:
        v = chans.get(ch)
        if v and v not in known:
            problems.append(f"{ch} names {v}, which this clone has no tag "
                            f"for")
        if not v:
            problems.append(f"{ch} is not named in channels.json — the "
                            f"installer takes the newest release for it")
    shown = rows if limit is None else rows[:limit]
    releases = []
    for tag, date, subject in shown:
        marks = [ch for ch in CHANNELS if pointers.get(ch) == tag]
        if box.get("release") == tag:
            marks.append("this-box")
        releases.append({"tag": tag, "date": date,
                         "subject": headline(repo, tag, subject),
                         "marks": marks})
    return {"source": str(repo), "source_kind": source_kind,
            "online": online, "offline_reason": None if online else why,
            "channels_file": where, "channels": pointers,
            "this_box": box, "problems": problems,
            "releases": releases, "total": len(rows)}


def render(st: Dict[str, Any], prog: str = "tjs",
           width_: Optional[int] = None) -> str:
    """The text page for `tjs channels`, in the house layout
    (docs/output-style.md): a title naming where it reads, the channels
    and this machine as aligned `label:  value` lines, then the releases
    as a table whose CHANGELOG column is cut to fit the width."""
    from taxjson.lib.out import Doc
    kind = f"{st['source_kind']} " if st.get("source_kind") else ""
    d = Doc(f"RELEASE CHANNELS — from the {kind}{st['source']}"
            + (f" ({st['channels_file']})" if st["channels_file"] else
               " (no channels.json yet)"), width_=width_)
    if not st["online"]:
        reason = st["offline_reason"] or ""
        if reason.startswith("not read: "):
            d.para(f"(the releases were NOT read now — showing the last "
                   f"reading: {reason[len('not read: '):]})")
        else:
            d.para(f"(offline — showing what this clone already knows: "
                   f"{reason})")
    d.blank()
    ch = st["channels"]
    pairs = [(name, ch.get(name) or "(not set)") for name in CHANNELS]
    box = st["this_box"]
    if box["installed"]:
        on = (box["release"] or
              (f"{box['branch']} @ {box['commit']}" if box["branch"]
               else f"{box['commit']} (not a release)"))
        extra = f", channel {box['channel']}" if box["channel"] else ""
        pairs.append(("this box", f"{on}  ({box['dir']}{extra})"))
    else:
        pairs.append(("this box", "no default release is set (tjs versions; "
                      "tjs upgrade installs one)"))
    d.kv(pairs, "  ")
    for p in st["problems"]:
        d.item(p, "  ")
    d.section("RELEASES")
    if not st["releases"]:
        d.para("(no releases yet)", "  ")
    else:
        marks = [("←" + " ".join(r["marks"])) if r["marks"] else ""
                 for r in st["releases"]]
        mw = max(len(m) for m in marks)
        lead = 2 + 9 + 1 + 10 + 2 + (mw + 2 if mw else 0)
        # The subject is the release's first CHANGELOG entry: cut to the
        # room left on the line (70 columns at most, as before).
        room = 70 if d.w <= 0 else max(20, min(70, d.w - lead))
        for r, m in zip(st["releases"], marks):
            subj = r["subject"]
            if len(subj) > room:
                # Cut the entry, keep its "(+N more)" count.
                import re as _re
                m_ = _re.match(r"(.*?)( \(\+\d+ more\))\Z", subj)
                head, tail = (m_.group(1), m_.group(2)) if m_ else (subj, "")
                head = head[:max(8, room - len(tail) - 1)].rstrip()
                subj = head + "…" + tail
            d.line((f"  {r['tag']:<9} {r['date']}  "
                    + (f"{m:<{mw}}  " if mw else "") + subj).rstrip())
    hidden = st["total"] - len(st["releases"])
    if hidden > 0:
        d.blank()
        d.para(f"… {hidden} older — {prog} channels all")
    return d.text()
