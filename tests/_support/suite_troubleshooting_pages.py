"""Shared test helpers: the two troubleshooting pages (backlog TJ-5631).

docs/troubleshooting.md holds whole the entries a supported install can
meet; docs/troubleshooting-history.md the entries whose Fix starts with
"upgrade" ("upgrade, then" a step of the user's included) that the cut it records (`<!-- cut at: vX.Y.Z -->`:
the stable release when the last release was prepared) or an older release
fixes, under the heading of their section, each leaving one line at the
end of its section in the main file, under
`#### Fixed in older releases (N)`. Read here on their own, not through
scripts/troubleshooting_history.py, which writes them.

Shared from: test_knowledge_pack, test_pack_pages_and_changelog_drift,
test_troubleshooting_history_mover, test_fast_gate, test_release_channels,
suite_history_pages
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
import _paths

MAIN = "docs/troubleshooting.md"
HISTORY = "docs/troubleshooting-history.md"
PAGES = (MAIN, HISTORY)
PAGE_OF = {"troubleshooting.md": MAIN, "troubleshooting-history.md": HISTORY}
POINTER_HEAD = re.compile(r"^#### Fixed in older releases \((\d+)\)$")
POINTER = re.compile(r"^- (.+) — fixed in v(\d+)\.(\d+)\.(\d+): in troubleshooting-history\.md$")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FIXED = re.compile(r"^- \*\*Fixed in:\*\*[ \t]*(.*)$", re.M)
FIX = re.compile(r"^- \*\*Fix:\*\*[ \t]*(.*)$", re.M)
CUT = re.compile(r"^<!-- cut at: v(\d+)\.(\d+)\.(\d+) -->$")
CUT_ANY = re.compile(r"^\s*<!--\s*cut\b", re.I)
# A link into either page, and one inside a page to its own heading.
LINK = re.compile(r"(troubleshooting(?:-history)?\.md)#([\w-]+)")
SELF_LINK = re.compile(r"\]\(#([\w-]+)\)")
# The files whose links into the pages must resolve (the files the mover
# rewrites); backlog.md is the dev repo's own record.
LINK_GLOBS = ("*.md", "docs/**/*.md", "src/**/*.py", "packages/**/*.py",
              "packages/**/*.md", ".github/**/*.md", "install.sh")


class Entry:
    """An entry: its title, its text (from its `### ` line to the next
    heading), its section and its first line's number."""

    def __init__(self, title, section, line):
        self.title, self.section, self.line, self.lines = title, section, line, []

    @property
    def text(self):
        return "".join(self.lines)


def entries(doc):
    """[Entry] of a page, in order."""
    out, section, cur = [], None, None
    for n, line in enumerate(doc.splitlines(keepends=True), 1):
        m = HEADING.match(line.rstrip("\n"))
        if m:
            cur = None
            if len(m.group(1)) == 2:
                section = m.group(2)
            elif len(m.group(1)) == 3:
                cur = Entry(line[4:].strip(), section, n)
                out.append(cur)
        if cur is not None:
            cur.lines.append(line)
    return out


def newest(text):
    """(the newest release an entry's Fixed in names, or None for `—`,
    `unreleased` or none; the Fixed in text, or None for no such line)."""
    m = FIXED.search(text)
    if not m:
        return None, None
    value = m.group(1).strip()
    rels = [tuple(map(int, v)) for v in re.findall(r"v(\d+)\.(\d+)\.(\d+)", value)]
    return (max(rels) if rels and "unreleased" not in value else None), value


def upgrade_fixes(text):
    """Whether an entry's Fix starts with "upgrade" ("upgrade, then" a
    step of the user's included; the test of
    test_pack_pages_and_changelog_drift)."""
    m = FIX.search(text)
    return bool(m) and m.group(1).strip().lower().startswith("upgrade")


def due(text, cut):
    """Whether the main page's entry TEXT belongs in the history page at
    CUT: the tests' own copy of the mover's one rule of what moves (`due`
    in scripts/troubleshooting_history.py): its Fix starts with "upgrade"
    and its newest Fixed in release is CUT or older. An entry whose Fix
    does not start with "upgrade" stays whole, whatever its release."""
    rel = newest(text)[0]
    return rel is not None and rel <= cut and upgrade_fixes(text)


class Block:
    """A section's `#### Fixed in older releases (N)` block: its section,
    the N it says, its pointer lines (title, release, line number), the
    lines under it that are no pointer line, and whether an entry follows
    it in its section."""

    def __init__(self, section, said, line):
        self.section, self.said, self.line = section, said, line
        self.pointers, self.strays, self.entry_after = [], [], False


def blocks(doc):
    """[Block] of a page, in order."""
    out, section, cur = [], None, None
    for n, line in enumerate(doc.splitlines(), 1):
        m = HEADING.match(line)
        if m:
            level = len(m.group(1))
            if level == 2:
                section, cur = m.group(2), None
            elif level == 4 and POINTER_HEAD.match(line):
                cur = Block(section, int(POINTER_HEAD.match(line).group(1)), n)
                out.append(cur)
            else:
                if cur is not None and level == 3:
                    cur.entry_after = True
                cur = None
            continue
        if cur is not None and line.strip():
            p = POINTER.match(line)
            if p:
                cur.pointers.append((p.group(1), tuple(map(int, p.group(2, 3, 4))), n))
            else:
                cur.strays.append(n)
    return out


def sections(doc):
    return [m.group(2) for m in map(HEADING.match, doc.splitlines())
            if m and len(m.group(1)) == 2]


def stable(root):
    """The release channels.json names for stable, as (x, y, z)."""
    value = json.loads((Path(root) / "channels.json").read_text(encoding="utf-8"))["stable"]
    return tuple(map(int, re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", value).groups()))


def cuts(doc):
    """[(line number, (x, y, z), or None for a line that starts like a cut
    line and is not one)] of the cut lines before a page's first section."""
    out = []
    for n, line in enumerate(doc.splitlines(), 1):
        if line.startswith("## "):
            break
        if CUT_ANY.match(line):
            m = CUT.match(line)
            out.append((n, tuple(map(int, m.groups())) if m else None))
    return out


def cut(root):
    """The release the history page records its cut at, as (x, y, z); None
    without exactly one well-formed cut line."""
    path = Path(root) / HISTORY
    found = cuts(path.read_text(encoding="utf-8")) if path.is_file() else []
    return found[0][1] if len(found) == 1 else None


def anchors(doc):
    """The anchors GitHub gives a page's headings (a repeated one -1, -2)."""
    out, seen = set(), {}
    for line in doc.splitlines():
        m = HEADING.match(line)
        if m:
            s = re.sub(r"[^\w\- ]", "", m.group(2).lower()).replace(" ", "-")
            k = seen.get(s, 0)
            seen[s] = k + 1
            out.add(s if k == 0 else f"{s}-{k}")
    return out


def tracked(root):
    """The files git tracks in ROOT, a checkout's top; None for a tree
    that is no checkout (all its files count), as the mover reads them:
    an ignored file (a build folder's copy) is never rewritten."""
    root = Path(root)
    if not (root / ".git").exists():
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, env=env,
                       stdin=subprocess.DEVNULL, check=True)
    return {p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p}


def link_files(root):
    """LINK_GLOBS' files git tracks (`tracked`), but backlog.md and the two
    pages."""
    root, known, seen, out = Path(root), tracked(root), set(), []
    for g in LINK_GLOBS:
        for p in sorted(root.glob(g)):
            rel = p.relative_to(root).as_posix()
            if (rel not in seen and rel != "backlog.md" and rel not in PAGES and p.is_file()
                    and (known is None or rel in known)):
                seen.add(rel)
                out.append(rel)
    return out


def links(root):
    """(file, line number, page, anchor) of every link into either page
    from another file."""
    root = Path(root)
    for rel in link_files(root):
        for n, line in enumerate((root / rel).read_text(encoding="utf-8").splitlines(), 1):
            for m in LINK.finditer(line):
                yield rel, n, PAGE_OF[m.group(1)], m.group(2)


def page_links(doc):
    """(line number, link) of each link inside a page to a heading of
    either page: `troubleshooting(-history).md#…` or `(#…)`."""
    for n, line in enumerate(doc.splitlines(), 1):
        for m in LINK.finditer(line):
            yield n, m.group(0)
        for m in SELF_LINK.finditer(line):
            yield n, "#" + m.group(1)


def all_entries(root):
    """[Entry] of both pages: the main page's, then the history page's."""
    root = Path(root)
    return [e for page in PAGES if (root / page).is_file()
            for e in entries((root / page).read_text(encoding="utf-8"))]


# ---- a made-up repository's pages, for the mover and promote tests --------

_ENTRY = ("### {title}\n- **Check:** `tjs sanity`, then the made-up export.\n"
          "- **Cause:** a made-up cause.\n- **Fix:** upgrade.\n- **Fixed in:** {fixed}\n"
          "- **Code:** `src/taxjson/lib/out.py` — `show`\n")


def entry(title, fixed):
    """A complete entry of a page, its Fixed in FIXED (`` `v0.3.0` ``, —,
    unreleased)."""
    return _ENTRY.format(title=title, fixed=fixed)


FIXTURE_MAIN = ("# Troubleshooting\n\nKnown problems, made up.\n\n## Setting up\n\n"
                + entry('"Error: alpha" on a made-up input', "`v0.3.0`") + "\n"
                + entry('"Warning: beta" with a blank cell', "`v0.4.0`") + "\n"
                + entry('"Error: gamma" from a setting', "—")
                + "\n#### Fixed in older releases (1)\n\n"
                "- \"Error: old\" in a release before — fixed in v0.1.0: in "
                "troubleshooting-history.md\n\n## Crypto\n\n"
                + entry('"Error: delta" for a coin', "unreleased") + "\n"
                + entry('"Error: epsilon" twice', "`v0.3.0`"))
FIXTURE_HISTORY = ("# Troubleshooting: fixed in older releases\n\n<!-- cut at: v0.2.0 -->\n\n"
                   "The older entries, made up.\n\n"
                   "## Setting up\n\n" + entry('"Error: old" in a release before', "`v0.1.0`"))
FIXTURE_COMMANDS = ("# Commands\n\nSee [alpha](troubleshooting.md#error-alpha-on-a-made-up-input),\n"
                    "[old](troubleshooting-history.md#error-old-in-a-release-before),\n"
                    "[gamma](troubleshooting.md#error-gamma-from-a-setting) and "
                    "[the section](troubleshooting.md#crypto).\n")
FIXTURE_SOURCE = ('"""A made-up message."""\nTEXT = ("see docs/troubleshooting.md#error-epsilon-twice "\n'
                  '        "and docs/troubleshooting.md#error-delta-for-a-coin")\n')


def write_fixture(root, stable="v0.2.0"):
    """ROOT with the made-up pages (cut at v0.2.0; stable STABLE in
    channels.json, unless it is None), a user page and a source file
    linking into them. Stable v0.2.0 leaves nothing to move; v0.3.0 moves
    alpha and epsilon."""
    root = Path(root)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "src" / "taxjson").mkdir(parents=True, exist_ok=True)
    (root / MAIN).write_text(FIXTURE_MAIN, encoding="utf-8")
    (root / HISTORY).write_text(FIXTURE_HISTORY, encoding="utf-8")
    (root / "docs" / "commands.md").write_text(FIXTURE_COMMANDS, encoding="utf-8")
    (root / "src" / "taxjson" / "msg.py").write_text(FIXTURE_SOURCE, encoding="utf-8")
    if stable:
        (root / "channels.json").write_text(json.dumps({"stable": stable, "beta": stable}, indent=2)
                                            + "\n", encoding="utf-8")


def commit_pages(dev, git, files):
    """FILES ({path: text}) and the mover, committed on DEV's main and
    pushed to origin with GIT (a test's git runner: git(cwd, *args))."""
    dev = Path(dev)
    (dev / "scripts").mkdir(exist_ok=True)
    shutil.copy(_paths.REPO / "scripts" / "troubleshooting_history.py", dev / "scripts")
    for rel, text in files.items():
        (dev / rel).parent.mkdir(parents=True, exist_ok=True)
        (dev / rel).write_text(text, encoding="utf-8")
    git(dev, "add", "-A")
    git(dev, "commit", "-q", "-m", "troubleshooting pages")
    git(dev, "push", "-q", "origin", "main")
