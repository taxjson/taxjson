"""Shared test helpers: the history pages and the renamed commands.

docs/troubleshooting.md, docs/troubleshooting-history.md and
docs/upgrading.md keep each entry in the words it was written with: one
fixed in a release before a command was renamed names the command as that
release printed it, and so does the line a moved entry leaves in
docs/troubleshooting.md (its title).

Shared from: test_knowledge_pack, test_elections_rename_edges
"""
import re
from _support.suite_troubleshooting_pages import PAGES, POINTER

# The release that renamed each old command name (cli/parser.RENAMED_COMMANDS).
RENAMED_IN = {"elect": (3, 0, 0)}
HISTORY = PAGES + ("docs/upgrading.md",)
_VER = r"v(\d+)\.(\d+)\.(\d+)"


def history_releases(path, lines):
    """Per line of a history page, the release its entry was fixed in: a
    troubleshooting entry's Fixed in (from its `### ` line to the next
    heading), a moved entry's line its own "fixed in vX.Y.Z", an upgrading
    line's `### vX.Y.Z` section or its own "fixed in vX.Y.Z"; None
    anywhere else."""
    out = [None] * len(lines)
    if path not in HISTORY:
        return out
    if path in PAGES:
        heads = [i for i, ln in enumerate(lines) if re.match(r"#{1,6} ", ln)] + [len(lines)]
        for a, b in zip(heads, heads[1:]):
            if not lines[a].startswith("### "):
                continue
            fixed = next((m for ln in lines[a:b] for m in [re.match(
                r"^- \*\*Fixed in:\*\*.*?`" + _VER + "`", ln)] if m), None)
            for i in range(a, b):
                out[i] = tuple(map(int, fixed.groups())) if fixed else None
        for i, ln in enumerate(lines):
            p = POINTER.match(ln)
            if p:
                out[i] = tuple(map(int, p.group(2, 3, 4)))
        return out
    rel = None
    for i, ln in enumerate(lines):
        m = re.match(r"^### " + _VER + r"\s*$", ln)
        if m or ln.startswith(("## ", "### ")):
            rel = tuple(map(int, m.groups())) if m else None
        own = re.search(r"\bfixed in " + _VER + r"\b", ln)
        out[i] = tuple(map(int, own.groups())) if own else rel
    return out


def renamed_ok(name, release):
    """An old command `name` may stand in a line of an entry fixed in
    `release` (history_releases): one before its rename."""
    old = RENAMED_IN.get(name)
    return bool(old) and release is not None and release < old
