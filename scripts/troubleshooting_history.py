#!/usr/bin/env python3
"""troubleshooting_history: move the bugs an upgrade to the stable release
fixes out of docs/troubleshooting.md (backlog TJ-5631).

docs/troubleshooting.md keeps whole the entries a supported install can
still meet. An entry the cut makes due (`due`, the one rule of what moves:
its **Fix** starts with "upgrade", "upgrade, then <a step of the user's>"
included, and its newest "Fixed in" release is the cut or older) moves,
byte for byte, into docs/troubleshooting-history.md, under the heading of
its section there (new entries after the ones already there). An entry
whose Fix does not start with "upgrade" stays whole, whatever its release,
and so does one whose Fixed in is `—`, `unreleased` or a release newer
than the cut.
The main file keeps one line for each entry of the history file at the
end of its section, under `#### Fixed in older releases (N)`:

    - <its title> — fixed in vX.Y.Z: in troubleshooting-history.md

That line holds the title alone: a message quoted only in a moved entry's
text is in the history file, so a search reads both files
(`grep -n 'text' docs/troubleshooting*.md`).

The cut is the stable release (the "stable" value of channels.json) as of
the last run, recorded as one line near the top of the history file,
`<!-- cut at: vX.Y.Z -->`, which tests/test_knowledge_pack.py reads. It
only moves forward: with stable older than the recorded cut (a rollback)
the cut stays, and the run says so.

A link to a heading
that moved (`docs/troubleshooting.md#anchor` in src/, packages/, the user
pages in docs/, the root pages and the issue templates: the files git
tracks, every file in a tree that is no checkout) is rewritten to the
file and anchor the heading has now; the two troubleshooting files' own
text is never rewritten (a moved entry stays byte for byte as written),
and tests/test_knowledge_pack.py allows no link to a heading inside them.
An entry already in the history file whose "Fixed in" names a release
newer than the cut stays whole there, and the run says so; its line names
that release.

A second run changes nothing. A page it cannot move safely is refused
with nothing written: an entry with two Fixed in lines, or one whose value
goes on past its line; an entry of the history file whose Fix does not
start with "upgrade" (it goes back whole to the main file); a line under
"Fixed in older releases" whose entry neither file holds, or such lines
and no history file (the lines are written from the history file's
entries: a run would drop the last trace of an entry lost by mistake). `scripts/release.sh vX.Y.Z --prepare` runs
it, inside the version commit; tests/test_knowledge_pack.py checks what it
leaves.

  python3 -I scripts/troubleshooting_history.py           move, write, say what moved
  python3 -I scripts/troubleshooting_history.py --check   exit 1 if a run would change a file
  python3 -I scripts/troubleshooting_history.py --list    the files a run would change, one a line
      --stable vX.Y.Z   this release instead of channels.json's (the test: the recorded cut)
      --root DIR        the repository (default: the one this script is in)

Exit 0; 1 (--check: a run would change a file); 2 (refused: nothing written).
Standard library only.
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MAIN = "docs/troubleshooting.md"
HISTORY = "docs/troubleshooting-history.md"
NAMES = {MAIN: "troubleshooting.md", HISTORY: "troubleshooting-history.md"}
BY_NAME = {v: k for k, v in NAMES.items()}
POINTER_HEAD = "#### Fixed in older releases"
POINTER_WORDS = POINTER_HEAD[5:]
POINTER_TAIL = ": in troubleshooting-history.md"
_POINTER_HEAD = re.compile(r"^#### Fixed in older releases \((\d+)\)\s*$")
_POINTER = re.compile(r"^- (.+) — fixed in (v\d+\.\d+\.\d+)" + re.escape(POINTER_TAIL) + r"$")
_HEADING = re.compile(r"^(#{1,6}) (.*?)\s*$")
_FIXED = re.compile(r"^- \*\*Fixed in:\*\*[ \t]*(.*)$", re.M)
_FIX = re.compile(r"^- \*\*Fix:\*\*[ \t]*(.*)$", re.M)
_VERSION = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
_RELEASE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
CUT_LINE = "<!-- cut at: {} -->\n"
_CUT = re.compile(r"^<!-- cut at: v(\d+)\.(\d+)\.(\d+) -->$")
_CUT_ANY = re.compile(r"^\s*<!--\s*cut\b", re.I)
# A link into either file: the path before it is kept, the name and the
# anchor are what a move changes.
LINK = re.compile(r"(?<![\w.-])((?:[\w.-]+/)*)(troubleshooting(?:-history)?\.md)#([\w-]+)")
LINK_GLOBS = ("*.md", "docs/**/*.md", "src/**/*.py", "packages/**/*.py",
              "packages/**/*.md", ".github/**/*.md", "install.sh")
# A value that goes on past its Fixed in line.
_GOES_ON = re.compile(r"^[ \t]+\S")
# backlog.md is the dev repo's record (never published, never rewritten).
LINK_SKIP = ("backlog.md", MAIN, HISTORY)
HISTORY_PREAMBLE = """# Troubleshooting: fixed in older releases

The entries of `docs/troubleshooting.md` fixed in the stable release or
an older one whose **Fix** starts with "upgrade", each kept whole as it
was written, under the heading of its section there. That includes a Fix
of "upgrade, then" a step of yours: on any release, read the whole entry
and take that step. An entry whose Fix does not start with "upgrade"
stays whole in `docs/troubleshooting.md`, whatever its release.
`docs/troubleshooting.md` keeps one line for each entry here, its title,
at the end of its section under "Fixed in older releases"; a message an
entry quotes below its title is only here, so search both pages (`grep
-n 'text' docs/troubleshooting*.md`). On an install older than the
release an entry names (`tjs --version`), the fix starts with upgrading
(`tjs upgrade`). An entry names commands and messages as that release
printed them. `scripts/troubleshooting_history.py` moves the entries
when a release is prepared (`scripts/release.sh vX.Y.Z --prepare` runs
it); the line above records the stable release it last cut at.
"""


class Refused(Exception):
    """Nothing is written: the page is not in a shape the mover knows."""


class Chunk:
    """A run of a page's lines: a section's heading (with any text before
    its first entry), an entry, or a section's block of pointer lines."""

    def __init__(self, kind, line, n, title=""):
        self.kind, self.lines, self.n, self.title = kind, [line], n, title

    def text(self):
        return "".join(self.lines)

    def body(self):
        """The text without its trailing blank lines: what moves, byte
        for byte."""
        lines = list(self.lines)
        while len(lines) > 1 and not lines[-1].strip():
            lines.pop()
        text = "".join(lines)
        return text if text.endswith("\n") else text + "\n"


def _vstr(rel):
    return "v%d.%d.%d" % rel


def fixed_in(body):
    """(newest release, Fixed in text) of an entry; the release is None
    for `—`, `unreleased` or no release named; (None, None) for no Fixed
    in line."""
    m = _FIXED.search(body)
    if not m:
        return None, None
    value = m.group(1).strip()
    rels = [tuple(map(int, v)) for v in _VERSION.findall(value)]
    if "unreleased" in value or not rels:
        return None, value
    return max(rels), value


def upgrade_fixes(body):
    """Whether an entry's Fix starts with "upgrade" ("upgrade, then" a
    step of the user's included): the test of what may move."""
    m = _FIX.search(body)
    return bool(m) and m.group(1).strip().lower().startswith("upgrade")


def due(body, cut):
    """Whether an entry of the main file moves at CUT: the one rule of
    what moves (tests/_support/suite_troubleshooting_pages.py `due` is the
    tests' own copy): its Fix starts with "upgrade" (`upgrade_fixes`) and
    its newest Fixed in release is CUT or older."""
    rel = fixed_in(body)[0]
    return rel is not None and rel <= cut and upgrade_fixes(body)


def parse(text, where):
    """(preamble lines, [(section name, [Chunk])]) of a troubleshooting
    page; the first chunk of a section is its heading."""
    preamble, sections = [], []
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        bare = line.rstrip("\r\n")
        m = _HEADING.match(bare)
        level = len(m.group(1)) if m else 0
        if level == 2:
            sections.append((m.group(2).strip(), [Chunk("head", line, n)]))
        elif not sections:
            if level > 1:
                raise Refused(f"{where}:{n}: a heading before the first section (## ...)")
            preamble.append(line)
        elif level == 3:
            sections[-1][1].append(Chunk("entry", line, n, bare[4:].strip()))
        elif level == 4 and _POINTER_HEAD.match(bare):
            sections[-1][1].append(Chunk("pointers", line, n))
        elif level:
            raise Refused(f"{where}:{n}: a heading this page has no place for: {bare[:70]}")
        else:
            sections[-1][1][-1].lines.append(line)
    names = collections.Counter(name for name, _ in sections)
    dup = sorted(x for x, k in names.items() if k > 1)
    if dup:
        raise Refused(f"{where}: two sections are named {dup[0]!r}: give one another name")
    for _, chunks in sections:
        for c in chunks:
            if c.kind == "pointers":
                for k, line in enumerate(c.lines[1:], c.n + 1):
                    if line.strip() and not _POINTER.match(line.rstrip("\r\n")):
                        raise Refused(f"{where}:{k}: a line under \"{POINTER_HEAD} (N)\" "
                                      "that is no pointer line")
    return preamble, sections


def _slug(heading):
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def anchors(text, where):
    """{anchor: the heading it is}, as GitHub names a page's anchors (a
    repeated one gets -1, -2): an entry by its title (whichever file holds
    it), any other heading by the file, its level and its section."""
    out, seen, section = {}, {}, ""
    for line in text.splitlines():
        m = _HEADING.match(line)
        if not m:
            continue
        level, words = len(m.group(1)), m.group(2)
        if level == 2:
            section = words.strip()
        if level == 3:
            key = ("entry", words.strip())
        elif level == 4:
            key = (where, "pointers", section)
        else:
            key = (where, level, section if level == 2 else words.strip())
        s = _slug(words)
        k = seen.get(s, 0)
        seen[s] = k + 1
        out[s if k == 0 else f"{s}-{k}"] = key
    return out


def _check_titles(main, hist):
    """Refused for a title that two entries carry: in one file, or a
    whole entry of the main file and one of the history file."""
    mt = [c.title for _, cs in main for c in cs if c.kind == "entry"]
    ht = [c.title for _, cs in hist for c in cs if c.kind == "entry"]
    for where, titles in ((MAIN, mt), (HISTORY, ht)):
        dup = sorted(t for t, k in collections.Counter(titles).items() if k > 1)
        if dup:
            raise Refused(f"{where}: {len(dup)} title(s) carried by two entries, such as "
                          f"\"{dup[0][:70]}\": give one of them another title")
    both = sorted(set(mt) & set(ht))
    if both:
        raise Refused(f"\"{both[0][:70]}\" is the title of a whole entry in {MAIN} and of one in "
                      f"{HISTORY} ({len(both)} such): give one another title, or merge them")


def _check_fixed(sections, where):
    """Refused for an entry with a second Fixed in line, or whose value
    goes on past its line: the move reads the one line."""
    for _, chunks in sections:
        for c in chunks:
            if c.kind != "entry":
                continue
            at = [k for k, line in enumerate(c.lines) if _FIXED.match(line)]
            if len(at) > 1:
                raise Refused(f"{where}:{c.n + at[1]}: \"{c.title[:60]}\": a second Fixed in line: "
                              "keep one, naming each release that fixed it")
            if at and at[0] + 1 < len(c.lines) and _GOES_ON.match(c.lines[at[0] + 1]):
                raise Refused(f"{where}:{c.n + at[0] + 1}: \"{c.title[:60]}\": its Fixed in value "
                              "goes on past its line: write it on the one line")


def _check_pointers(main, hist, hist_text):
    """Refused for lines under "Fixed in older releases" and no history
    file, and for a line whose entry neither file holds: the lines are
    written from the history file's entries, so a run would drop the last
    trace of an entry lost by mistake."""
    blocks = [c for _, cs in main for c in cs if c.kind == "pointers"]
    if blocks and hist_text is None:
        raise Refused(f"{HISTORY} is missing, and {MAIN}:{blocks[0].n} has lines under "
                      f"\"{POINTER_WORDS}\" for the entries it held: restore it from git; a run "
                      "without it would drop every line")
    held = {c.title for _, cs in main + hist for c in cs if c.kind == "entry"}
    lost = [(k, m.group(1)) for c in blocks for k, line in enumerate(c.lines[1:], c.n + 1)
            for m in [_POINTER.match(line.rstrip("\r\n"))] if m and m.group(1) not in held]
    if lost:
        k, title = lost[0]
        raise Refused(f"{MAIN}:{k}: \"{title[:60]}\" is the title of no entry in either file "
                      f"({len(lost)} such line(s)): put its entry back in {HISTORY} from git, or "
                      "delete the line if it goes for good")


def _check_history(main, hist):
    names = {name for name, _ in main}
    for name, chunks in hist:
        if name not in names:
            raise Refused(f"{HISTORY}: the section \"{name}\" is no section of {MAIN}: "
                          "rename it as the main file names it")
        for c in chunks[1:]:
            if c.kind == "pointers":
                raise Refused(f"{HISTORY}:{c.n}: pointer lines belong in {MAIN}")
            rel, value = fixed_in(c.body())
            if rel is None:
                raise Refused(
                    f"{HISTORY}:{c.n}: \"{c.title[:60]}\": Fixed in is {value or 'missing'}, "
                    f"not a release: an entry fixed again after it moved goes back whole to "
                    f"{MAIN} (Fixed in: unreleased) and its line under \"{POINTER_WORDS}\" goes")
            if not upgrade_fixes(c.body()):
                raise Refused(
                    f"{HISTORY}:{c.n}: \"{c.title[:60]}\": its Fix does not start with \"upgrade\": "
                    f"such an entry goes back whole to {MAIN} and its line under "
                    f"\"{POINTER_WORDS}\" goes")


def read_cut(preamble, where):
    """The release the history file's cut line names (None: no such line).
    Refused for a line that starts like one and is not one, or for two."""
    found = []
    for line in preamble:
        bare = line.rstrip("\r\n")
        if _CUT_ANY.match(bare):
            m = _CUT.match(bare)
            if not m:
                raise Refused(f"{where}: {bare[:60]!r} is no cut line: write it "
                              f"{CUT_LINE.format('vX.Y.Z').strip()}")
            found.append(tuple(map(int, m.groups())))
    if len(found) > 1:
        raise Refused(f"{where}: {len(found)} cut lines: keep the one naming the newest release")
    return found[0] if found else None


def _with_cut(preamble, rel):
    """The history file's preamble with its cut line naming REL: in its
    place, or after the title, a blank line on each side."""
    line = CUT_LINE.format(_vstr(rel))
    out = list(preamble)
    for i, x in enumerate(out):
        if _CUT_ANY.match(x):
            out[i] = line
            return out
    k = 1 if out and out[0].startswith("# ") else 0
    rest = out[k:]
    while rest and not rest[0].strip():
        rest.pop(0)
    return out[:k] + (["\n"] if k else []) + [line] + (["\n"] + rest if rest else [])


class Plan:
    """What a run changes: the new text of each file it changes, the
    entries it moves, the ones left in the history file though newer than
    the cut, the links it rewrites per file, the stable release asked for,
    the cut recorded before (None: none) and the cut after (never older)."""

    def __init__(self, stable, old_cut):
        self.texts, self.moved, self.stays, self.links = {}, [], [], {}
        self.stable, self.old_cut = stable, old_cut
        self.cut = max(stable, old_cut) if old_cut else stable


def _join(items, original):
    """The page's text from its chunks in their new order. A chunk keeps
    its bytes; one now followed by something else than before gets the
    blank line it lacked, and a new last chunk ends with one newline."""
    after = {id(a): b for a, b in zip(original, original[1:])}
    out = []
    for i, c in enumerate(items):
        t = c.text()
        if i + 1 < len(items):
            if after.get(id(c)) is not items[i + 1] and not t.endswith("\n\n"):
                t = (t if t.endswith("\n") else t + "\n") + "\n"
        elif not original or c is not original[-1]:
            t = c.body().rstrip("\n") + "\n"
        out.append(t)
    return "".join(out)


def _pointer_chunk(entries):
    c = Chunk("pointers", f"{POINTER_HEAD} ({len(entries)})\n", 0)
    c.lines.append("\n")
    for e in entries:
        c.lines.append(f"- {e.title} — fixed in {_vstr(fixed_in(e.body())[0])}{POINTER_TAIL}\n")
    return c


def _history_text(preamble, hist, main):
    """The history file, written whole: its preamble, then its sections
    in the main file's order, an entry's body and a blank line each."""
    heads = {name: chunks[0] for name, chunks in hist}
    entries = {name: chunks[1:] for name, chunks in hist}
    parts = []
    for name, chunks in main:
        if not entries.get(name):
            continue
        head = heads.get(name) or Chunk("head", chunks[0].lines[0], 0)
        parts.append("\n".join([head.body()] + [e.body() for e in entries[name]]))
    pre = "".join(preamble).rstrip("\n") + "\n"
    return pre + "".join("\n" + p for p in parts)


def plan_texts(main_text, hist_text, stable):
    """The new main and history texts (None: unchanged) and the Plan: what
    moved, at the cut (STABLE, or the recorded cut if that is newer)."""
    pre, main = parse(main_text, MAIN)
    if hist_text is None:
        hpre, hist = HISTORY_PREAMBLE.splitlines(keepends=True), []
    else:
        hpre, hist = parse(hist_text, HISTORY)
    _check_fixed(main, MAIN)
    _check_fixed(hist, HISTORY)
    _check_titles(main, hist)
    _check_pointers(main, hist, hist_text)
    _check_history(main, hist)
    hist_entries = {name: list(chunks[1:]) for name, chunks in hist}
    plan = Plan(stable, read_cut(hpre, HISTORY) if hist_text is not None else None)
    cut = plan.cut
    for name, chunks in hist:
        for c in chunks[1:]:
            if not due(c.body(), cut):
                plan.stays.append((c.title, fixed_in(c.body())[0]))
    original = [Chunk("preamble", "".join(pre), 0)] if pre else []
    items = list(original)
    for name, chunks in main:
        original.extend(chunks)
        items.append(chunks[0])
        for c in chunks[1:]:
            if c.kind == "entry" and due(c.body(), cut):
                hist_entries.setdefault(name, []).append(c)
                plan.moved.append((c.title, fixed_in(c.body())[0]))
            elif c.kind == "entry":
                items.append(c)
        if hist_entries.get(name):
            items.append(_pointer_chunk(hist_entries[name]))
    new_main = _join(items, original)
    new_hist = None
    if hist_text is not None or plan.moved:
        heads = [(name, [chunks[0]] + hist_entries.get(name, [])) for name, chunks in hist]
        known = {name for name, _ in hist}
        heads += [(name, [Chunk("head", chunks[0].lines[0], 0)] + hist_entries[name])
                  for name, chunks in main if name not in known and hist_entries.get(name)]
        new_hist = _history_text(_with_cut(hpre, cut), heads, main)
    _check_kept(main_text, hist_text, new_main, new_hist)
    return (new_main if new_main != main_text else None,
            new_hist if new_hist != hist_text else None, plan)


def _bodies(text, where):
    if text is None:
        return []
    return sorted(c.body() for _, cs in parse(text, where)[1] for c in cs if c.kind == "entry")


def _check_kept(main_text, hist_text, new_main, new_hist):
    """Every entry is in the new files byte for byte, once."""
    before = sorted(_bodies(main_text, MAIN) + _bodies(hist_text, HISTORY))
    after = sorted(_bodies(new_main, MAIN) + _bodies(new_hist, HISTORY))
    if before != after:
        raise Refused("the move would change an entry's text (a bug of this script): nothing written")


def tracked(root):
    """The files git tracks in ROOT, a checkout's top (None: ROOT is no
    checkout, such as a `git archive` copy, which holds tracked files
    alone). An ignored or untracked file is never written: release.sh's
    `git add` would refuse an ignored one."""
    if not (root / ".git").exists():
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True,
                           env=env, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise Refused(f"git ls-files: {e.__class__.__name__}: the links to rewrite are in the "
                      "files git tracks")
    if r.returncode:
        said = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Refused(f"git ls-files failed in {root} ({said[0][:80] if said else r.returncode}): "
                      "the links to rewrite are in the files git tracks")
    return {p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p}


def link_files(root):
    """The files whose links into the two files follow a move: LINK_GLOBS,
    of those git tracks (`tracked`)."""
    known, seen, out = tracked(root), set(), []
    for g in LINK_GLOBS:
        for p in sorted(root.glob(g)):
            rel = p.relative_to(root).as_posix()
            if rel in seen or rel in LINK_SKIP or not p.is_file() or p.is_symlink():
                continue
            if known is not None and rel not in known:
                continue
            seen.add(rel)
            out.append(rel)
    return out


def rewrite_links(text, before, after):
    """TEXT with each link to a heading that moved pointed at where it is
    now, and the count. A link to no heading is left as it is (the
    knowledge-pack test names it)."""
    where_now = {}
    for path, amap in after.items():
        for anchor, key in amap.items():
            where_now.setdefault(key, (path, anchor))
    n = 0

    def fix(m):
        nonlocal n
        path = BY_NAME[m.group(2)]
        key = before[path].get(m.group(3))
        now = where_now.get(key) if key else None
        if not now or now == (path, m.group(3)):
            return m.group(0)
        n += 1
        return m.group(1) + NAMES[now[0]] + "#" + now[1]
    return LINK.sub(fix, text), n


def stable_release(root, given):
    if given is not None:
        m = _RELEASE.match(given)
        if not m:
            raise Refused(f"--stable {given!r}: a release is vX.Y.Z")
        return tuple(map(int, m.groups()))
    try:
        value = json.loads((root / "channels.json").read_text(encoding="utf-8")).get("stable")
    except (OSError, ValueError, AttributeError) as e:
        raise Refused(f"channels.json: no \"stable\" release read ({e.__class__.__name__})")
    m = _RELEASE.match(value) if isinstance(value, str) else None
    if not m:
        raise Refused(f"channels.json: \"stable\" is {value!r}, not a vX.Y.Z release")
    return tuple(map(int, m.groups()))


def _read(path):
    return path.read_bytes().decode("utf-8") if path.is_file() else None


def plan_repo(root, stable):
    main_text = _read(root / MAIN)
    if main_text is None:
        raise Refused(f"{MAIN} is missing")
    hist_text = _read(root / HISTORY)
    new_main, new_hist, plan = plan_texts(main_text, hist_text, stable)
    if new_main is not None:
        plan.texts[MAIN] = new_main
    if new_hist is not None:
        plan.texts[HISTORY] = new_hist
    before = {MAIN: anchors(main_text, MAIN), HISTORY: anchors(hist_text or "", HISTORY)}
    after = {MAIN: anchors(plan.texts.get(MAIN, main_text), MAIN),
             HISTORY: anchors(plan.texts.get(HISTORY, hist_text or ""), HISTORY)}
    if before != after:
        for rel in link_files(root):
            text = _read(root / rel)
            if "troubleshooting" not in text:
                continue
            new, n = rewrite_links(text, before, after)
            if n:
                plan.texts[rel], plan.links[rel] = new, n
    again = plan_texts(plan.texts.get(MAIN, main_text), plan.texts.get(HISTORY, hist_text), stable)
    if again[0] is not None or again[1] is not None:
        raise Refused("a second run would move more (a bug of this script): nothing written")
    return plan


def write(path, text):
    """TEXT into PATH through a temporary file beside it, its mode kept."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.chmod(tmp, path.stat().st_mode & 0o7777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _entries(n):
    return f"{n} entr{'y' if n == 1 else 'ies'}"


def _behind(plan):
    """The line for a stable release older than the recorded cut, or None."""
    if plan.old_cut is None or plan.stable >= plan.old_cut:
        return None
    return (f"Info: stable {_vstr(plan.stable)} is older than the cut {_vstr(plan.old_cut)} "
            f"recorded in {HISTORY}: the cut never moves back, so it stays at {_vstr(plan.old_cut)}")


def _said(plan):
    s = _vstr(plan.cut)
    lines = []
    if plan.moved:
        lines.append(f"Info: moved {_entries(len(plan.moved))} an upgrade fixes, fixed by {s} or "
                     f"earlier, to {HISTORY}; "
                     f"each leaves one line under \"{POINTER_WORDS}\" in its section")
    else:
        lines.append(f"Info: nothing to move: no whole entry of {MAIN} is one an upgrade fixes, "
                     f"fixed by {s} or earlier")
    if HISTORY in plan.texts and plan.cut != plan.old_cut:
        was = f"was {_vstr(plan.old_cut)}" if plan.old_cut else "none recorded before"
        lines.append(f"Info: {HISTORY} records the cut at {s} ({was})")
    if _behind(plan):
        lines.append(_behind(plan))
    if plan.links:
        per = ", ".join(f"{p} {n}" for p, n in sorted(plan.links.items()))
        lines.append(f"Info: rewrote {sum(plan.links.values())} links to a heading that moved: {per}")
    for title, rel in plan.stays[:5]:
        cut = title if len(title) <= 60 else title[:57] + "..."
        lines.append(f"Info: \"{cut}\": fixed in {_vstr(rel)}, newer than the cut {s}: "
                     f"its whole entry stays in {HISTORY}")
    if len(plan.stays) > 5:
        lines.append(f"Info: {_entries(len(plan.stays) - 5)} more of {HISTORY} are fixed in a release "
                     f"newer than the cut {s}: they stay there whole too")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="scripts/troubleshooting_history.py",
        description="Move the entries of docs/troubleshooting.md that the stable release "
                    "fixes into docs/troubleshooting-history.md (backlog TJ-5631).")
    ap.add_argument("--check", action="store_true", help="exit 1 if a run would change a file")
    ap.add_argument("--list", action="store_true",
                    help="print the files a run would change, one a line; change nothing")
    ap.add_argument("--stable", metavar="vX.Y.Z", help="this release instead of channels.json's")
    ap.add_argument("--root", metavar="DIR", help="the repository (default: this script's)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    try:
        stable = stable_release(root, args.stable)
        plan = plan_repo(root, stable)
    except Refused as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if args.list:
        for rel in sorted(plan.texts):
            print(rel)
        return 0
    if args.check:
        if not plan.texts:
            print("\n".join([f"Info: nothing to move: {MAIN} holds no whole entry an upgrade fixes, "
                             f"fixed by {_vstr(plan.cut)} or earlier, and its lines, links and cut "
                             "are current"]
                            + [x for x in [_behind(plan)] if x]))
            return 0
        print(f"Error: a run would change {', '.join(sorted(plan.texts))} ({_entries(len(plan.moved))} "
              f"an upgrade fixes, fixed by {_vstr(plan.cut)} or earlier, to move): run "
              "python3 -I scripts/troubleshooting_history.py", file=sys.stderr)
        return 1
    for rel in [HISTORY, MAIN] + sorted(set(plan.texts) - {MAIN, HISTORY}):
        if rel in plan.texts:
            write(root / rel, plan.texts[rel])
    print("\n".join(_said(plan)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
