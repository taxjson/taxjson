"""The version commands: install, versions, use, default, upgrade,
uninstall (lib/versions) and compare-versions (lib/compare_versions)."""
import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from taxjson.pipeline.messages import _die, _die_input, _PROG
from taxjson.lib import out as _out
from taxjson.lib.command_log import ask as _ask_logged

if TYPE_CHECKING:
    from taxjson.lib.versions import VersionsError

# Said by `use` and its help: each version rewrites what a run generates.
ONE_COPY = ("Two versions must not share one project folder: each "
            "rewrites work/ and reports/. Compare on one COPY of the "
            "project per version.")


def _refuse(e: "VersionsError") -> None:
    """A lib/versions refusal as the command's error: exit 2 (usage,
    input) or 1 (an install or removal that failed)."""
    (_die if e.code == 1 else _die_input)(e.text, *e.details)


def cmd_install(args: argparse.Namespace) -> None:
    """`tjs install vX.Y.Z | stable | beta | latest`: a complete install
    of exactly that release in `<versions folder>/vX.Y.Z`, built by this
    taxjson's own install.sh (`--add`) through the versions folder's
    mirror of the remote. A channel's name is resolved to its release
    first, by the installer, which says it. No link, remembered channel,
    default or other install is changed. Already installed: said, exit
    0. An unknown release (asked of the remote before anything is
    cloned): exit 2. A build that fails: exit 1, no folder left."""
    from taxjson.lib import versions as vs
    try:
        if args.rebuild:
            # Built again in place (with the options given now, else as
            # it was): the installer takes this command's place.
            plan = vs.rebuild_plan(args.version)
            said = vs.development_said(repo=plan["repo"])
            if said:
                _out.show(said, sys.stderr)
            vs.run_upgrade(plan)
        plan = vs.install_plan(args.version)
        said = vs.development_said(repo=plan.get("repo"))
        if said and "installer" in plan:
            _out.show(said, sys.stderr)
        if plan["state"] == "installed" and "installer" not in plan:
            _out.put(f"{plan['tag']} is already installed side by side: "
                     f"{plan['dir']}")
            return
        if plan["tag"] and plan["state"] == "absent":
            vs.release_exists(plan)
        # (an installed release: the installer says so, nothing is
        # fetched or built, and it looks at the manager)
        sys.stdout.flush()
        vs.run_installer(plan)
    except vs.VersionsError as e:
        _refuse(e)


def cmd_default(args: argparse.Namespace) -> None:
    """`tjs default [vX.Y.Z] [--json]`: the release every shell runs.
    Alone it shows it (exit 1 when none is set, or the one set is not
    installed). With a release it makes that installed copy the default:
    this taxjson's install.sh (`--default`) writes the default file and
    the launchers. Refused, exit 2, nothing changed: a release that is
    not installed or is not its release any more, the development
    checkout, a channel's name."""
    import json
    from taxjson.lib import versions as vs
    from taxjson.lib.json_contract import versioned
    try:
        vs.posix_only(f"{_PROG} default")
        if not args.version:
            vs.layout_check()
            df = vs.status()["default"]
            doc = {"default": df["version"], "dir": df["dir"],
                   "state": df["state"], "previous": None}
            if args.json:
                _out.put(json.dumps(versioned(doc, "default"), indent=2))
            elif df["state"] == "ok":
                _out.put(f"default: {df['version']}  ({df['dir']})")
            if df["state"] == "unset":
                old = vs.old_install()
                if old:
                    _die("no default is set: this machine runs an "
                         f"install of the layout before the copies ({old})",
                         f"`{_PROG} upgrade` converts it: it builds its "
                         f"release as a copy and makes that the default. "
                         f"Then {_PROG} default vX.Y.Z moves it.")
                _die("no default is set",
                     f"Make an installed release the default: {_PROG} "
                     f"default vX.Y.Z (`{_PROG} versions` lists them). "
                     f"The channel's release, built when it is not "
                     f"installed: {_PROG} upgrade")
            if df["state"] == "broken":
                _die(f"the default is {df['version']}, and that copy is "
                     f"broken ({df['dir']})",
                     f"Another release: {_PROG} default vX.Y.Z "
                     f"(`{_PROG} versions` lists them; {_PROG} install "
                     f"vX.Y.Z adds one); then {_PROG} uninstall "
                     f"{df['version']}, {_PROG} install {df['version']}")
            if df["state"] == "missing":
                _die(f"the default is {df['version']}, which is not "
                     f"installed ({df['dir']})",
                     f"Another release: {_PROG} default vX.Y.Z; this one "
                     f"again: {_PROG} install {df['version']}")
            return
        plan = vs.default_plan(args.version)
        said = vs.development_said()
        if said:
            _out.show(said, sys.stderr)
        sys.stdout.flush()
        vs.run_default(plan, quiet=bool(args.json))
    except vs.VersionsError as e:
        _refuse(e)
    tag = plan["tag"]
    if args.json:
        _out.put(json.dumps(versioned(
            {"default": tag, "dir": str(plan["dir"]), "state": "ok",
             "previous": plan["previous"]}, "default"), indent=2))
        return
    # A copy git could not read is the default unchecked, said (as `tjs
    # use` says it); a shell switched to another version keeps running it.
    notes = []
    unchecked = vs.unchecked_note(tag)
    if unchecked:
        notes.append(unchecked)
    used = os.environ.get(vs.USE_ENV)
    if used and used != tag:
        notes.append(f"! this shell is switched to {used} ({_PROG} use): "
                     f"it keeps running that; {_PROG} use alone goes to "
                     f"the default")
    over = vs.override_note()
    if over:
        notes.append(f"! {over}")
    if notes:
        _out.show(notes, sys.stdout)


def cmd_upgrade(args: argparse.Namespace) -> None:
    """`tjs upgrade [vX.Y.Z | stable | beta | latest] [--dry-run]`: move
    the default to a newer release. Alone it follows the remembered
    channel (stable when none is); a channel's name is followed from now
    on; a release is gone to once, forwards or backwards, and the
    channel stays. This taxjson's install.sh does it, from a private
    temporary copy that takes this process's place (lib/versions
    run_upgrade): it reads the releases, builds the release as a copy
    when it is not installed, moves the default and says what the
    default was and is. The copy that was the default stays installed.
    An install of the layout before the copies is converted by the same
    run. Exit 0 also when there is nothing newer; 2 when refused
    (offline, a name that is no channel or release, another upgrade
    running); 1 when the releases cannot be read or a build fails:
    nothing is changed then."""
    from taxjson.lib import versions as vs
    try:
        plan = vs.upgrade_plan(args.version, dry_run=bool(args.dry_run))
        said = vs.development_said(repo=plan["repo"])
        if said:
            _out.show(said, sys.stderr)
        vs.run_upgrade(plan)
    except vs.VersionsError as e:
        _refuse(e)


def cmd_versions(args: argparse.Namespace) -> None:
    """`tjs versions [--json]`: the side-by-side copies, the default (the
    `tjs` on PATH outside any `use`) and the development checkout, the
    one `tjs` runs in this shell marked."""
    import json
    from taxjson.lib import older_install as oi
    from taxjson.lib import versions as vs
    try:
        st = vs.status(old_said=oi.versions_line)
    except vs.VersionsError as e:
        _refuse(e)
    if args.json:
        from taxjson.lib.json_contract import versioned
        _out.put(json.dumps(versioned(st, "versions"), indent=2))
    else:
        _out.put(vs.render(st))


def cmd_use(args: argparse.Namespace) -> None:
    """`tjs use [vX.Y.Z|dev]`: switch this shell to an installed version
    (none: back to the default). A program cannot change the shell that
    started it: `--init [bash|zsh]` prints the shell function that does
    (one eval line in the profile), which evals what `--emit` prints.
    Run without the function it switches nothing and says both ways,
    exit 2. A version that is not installed is refused, naming
    `tjs install`."""
    from taxjson.lib import versions as vs
    try:
        vs.posix_only("tjs use")
        if args.init is not None:
            if args.emit or args.version:
                _die_input("--init prints the shell function: give it "
                           "alone, or with the shell (bash, zsh)")
            shell = args.init or vs.shell_of()
            if shell is None:
                raise vs.VersionsError(
                    "which shell? tjs use --init bash, or zsh",
                    "$SHELL names neither. In another shell, name the "
                    "version for one command: TAXJSON_VERSION=vX.Y.Z "
                    "tjs ...")
            try:
                mgr = vs.manager_exe()
            except vs.VersionsError:
                mgr = None              # a copy's: the tjs on PATH
            _out.put(vs.init_code(shell, mgr).rstrip("\n"))
            return
        if args.emit or os.environ.get(vs.FUNCTION_ENV):
            # (the shell function's `tjs use VERSION`: the switch code)
            said = _out.message("note", vs.use_said(args.version),
                                prog=f"{_PROG} use", stream=sys.stderr)
            code = vs.use_code(args.version, said=said,
                               for_function=not args.emit)
            sys.stdout.write(code)
            return
        # Checked first: a version that is not installed is refused as
        # such, with or without the function.
        name, _bin = vs.resolve(args.version)
    except vs.VersionsError as e:
        _refuse(e)
    arg = f" {name}" if name else ""
    shell = vs.shell_of() or "bash"
    _die_input(
        f"nothing was switched: {_PROG} use cannot change the shell that "
        f"started it",
        f"This shell, now: eval \"$({_PROG} use --emit{arg})\"",
        f"Every new shell: add the line eval \"$({_PROG} use --init "
        f"{shell})\" to {vs.PROFILES[shell]}; then `{_PROG} use{arg}` "
        f"switches.",
        f"One command: TAXJSON_VERSION={name or 'vX.Y.Z'} {_PROG} ...")


def cmd_uninstall(args: argparse.Namespace) -> None:
    """`tjs uninstall vX.Y.Z [--yes]`: delete that copy's folder, asked
    first on a terminal (refused on a pipe without --yes). Only a marked
    copy inside the versions folder: never the production copy, a path
    or a link; never the default. The manager copy only when another
    installed release can run the version commands: the role moves to
    it first, said, and that one removes the copy."""
    from taxjson.lib import versions as vs
    if getattr(args, "older_install", False) is True:
        if args.version:
            _die_input("--older-install names no release: give it alone",
                       f"{_PROG} uninstall --older-install")
        return _uninstall_older(args)
    if not args.version:
        _die_input(f"which release? {_PROG} uninstall vX.Y.Z",
                   f"`{_PROG} versions` lists the releases installed. The "
                   f"install of the layout before the copies: {_PROG} "
                   f"uninstall --older-install")
    try:
        tag, folder = vs.uninstall_check(args.version)
        if not args.yes:
            if not sys.stdin.isatty():
                _die_input(f"{tag} not removed: this deletes {folder}",
                           f"Pass --yes to delete it: {_PROG} uninstall "
                           f"{tag} --yes")
            try:
                ans = _ask_logged(f"Delete {tag} ({folder})? [y/N] ")
            except EOFError:
                ans = ""
            if ans.strip().lower() not in ("y", "yes"):
                _die(f"{tag} not removed", "Nothing was deleted.")
        # Under the versions folder's lock (no default is moved to the
        # copy, no manager written, meanwhile), checked again. The
        # manager's role moves first, to a copy that stays; when the one
        # going is running this command, that copy finishes it (the lock
        # released: it takes it itself).
        hand_to = None
        with vs.state_locked():
            tag, folder = vs.uninstall_check(args.version)
            if vs.manager()["version"] == tag:
                heir = vs.manager_successor(tag)
                if heir is None:
                    raise vs.VersionsError(
                        f"{tag} runs the version commands for every "
                        f"copy, and no other installed release has them "
                        f"now: not removed")
                exe = vs.move_manager(heir)
                _out.put(f"{heir} now runs the version commands ({_PROG} "
                         f"versions, install, use, default, uninstall) "
                         f"for every copy")
                root = vs.running_root()
                if root is not None and root.resolve() == folder.resolve():
                    hand_to = exe
            if hand_to is None:
                vs.remove(tag, folder)
        if hand_to is not None:
            sys.stdout.flush()
            env = {k: v for k, v in os.environ.items()
                   if k != vs.SHIM_FROM_ENV}
            try:
                os.execve(str(hand_to), [str(hand_to), "uninstall", tag,
                                         "--yes"], env)
            except OSError as e:
                _die(f"{tag} not removed: could not start {hand_to} "
                     f"({e})", f"Run it: {hand_to} uninstall {tag}")
    except vs.VersionsError as e:
        _refuse(e)
    _out.put(f"{tag} uninstalled: {folder} removed")
    # What a rebuild of that release kept, or left, is not the copy: it
    # stays, said.
    left = [vs.aside_said(a) + " (not removed)"
            for a in vs.aside_folders() if a["version"] == tag]
    if left:
        _out.show(left, sys.stdout)


def _uninstall_older(args: argparse.Namespace) -> None:
    """`tjs uninstall --older-install [--yes]`: remove the folder of an
    install of the layout before the copies (lib/older_install), which
    `tjs upgrade` converted and left. Refused while anything still
    leads into it. It shows what is in the folder, then asks (a pipe
    needs --yes). A removal that was stopped is finished first, said.
    Only a folder that is positively an older install of taxjson
    (lib/older_install not_one). Exit 0: removed (or finished); 2:
    refused or not confirmed, nothing touched; 1: part of it could not
    be removed (what is left is named)."""
    from taxjson.lib import older_install as oi
    from taxjson.lib import versions as vs
    try:
        vs.posix_only(f"{_PROG} uninstall --older-install")
        vs.layout_check()
        where = oi.place()
        real = Path(os.path.realpath(where))
        finished = False
        ours, back, others = oi.leftovers(real)
        for aside in back:
            # (stopped before it deleted anything: back to its place)
            if oi.put_back(aside, real):
                _out.put(f"a removal of the older install was stopped "
                         f"before it deleted anything: the folder is back "
                         f"at its place ({real})")
            else:
                others.append(aside)
        for aside in ours:
            try:
                # (stopped between the mark and the folder: nothing left)
                os.rmdir(aside)
                continue
            except OSError:
                pass
            _out.put(f"a removal of the older install was stopped before "
                     f"it finished: finishing it ({aside})")
            left = oi.empty(aside)
            if left:
                _die("what is left of the older install could not be "
                     "removed", *left[:oi.SHOWN],
                     f"The rest of it is gone. Make these yours to write "
                     f"(chmod -R u+rwx {aside}), then run the command "
                     f"again; or remove them by hand.")
            _out.put("removed.")
            finished = True
        for other in others:
            _out.put(f"! {other} is not a folder this command left (no "
                     f"mark of it for {real}): left as it is")
        old = oi.find()
        if old is None:
            if finished:
                if where.is_symlink():
                    _out.put(f"! {where} is a link that leads nowhere now: "
                             f"removing it is yours")
                return
            _die_input(f"no older install found ({where})",
                       f"One elsewhere: TAXJSON_DIR=/its/folder {_PROG} "
                       f"uninstall --older-install")
        root = vs.running_root()
        if vs.default_tag() is None or (
                root is not None and root.resolve() == old):
            _die_input("the older install is what this machine still "
                       f"runs: not removed ({old})",
                       f"`{_PROG} upgrade` converts it first: it builds "
                       f"its release as a copy and makes that the default.")
        why = oi.not_one(old)
        if why:
            _die_input(f"{old} is not taken for an older install of "
                       f"taxjson: not removed", f"Why: {why}.",
                       "Nothing was touched. If it is yours to remove, "
                       "remove it by hand.")
        reach = oi.reached_by(old)
        if reach:
            _die_input(f"the older install is still in use: not removed "
                       f"({old})", *reach, "Nothing was touched.")
        info = oi.look(old)
        _out.put("\n".join(oi.said(info)))
        # What an installer's checkout never holds (commits of its own, a
        # stash, a git operation under way, a linked work tree), and
        # what could not be looked at: --yes does not answer for it.
        unsure = bool(info["unsure"])
        if unsure and not sys.stdin.isatty():
            _die_input(f"the older install not removed: {old}",
                       "The page above names what an installer's own "
                       "checkout never holds (its first lines), or what "
                       "could not be looked at: --yes does not answer for "
                       "that.",
                       "Answer the question on a terminal, or remove the "
                       "folder by hand. Nothing was touched.")
        if unsure or not args.yes:
            if not sys.stdin.isatty():
                _die_input(f"the older install not removed: this deletes "
                           f"{old}",
                           f"Pass --yes to delete it: {_PROG} uninstall "
                           f"--older-install --yes")
            try:
                ans = _ask_logged(f"Delete the older install ({old})? "
                                  f"[y/N] ")
            except EOFError:
                ans = ""
            if ans.strip().lower() not in ("y", "yes"):
                _die_input("the older install not removed (the answer was "
                           "not y or yes)", "Nothing was deleted.")
        with vs.state_locked():
            if oi.find() != old or oi.not_one(old) or oi.reached_by(old):
                _die_input("the older install changed while this command "
                           "waited: not removed", "Run it again.")
            left = oi.remove(old, seen=info["paths"])
    except vs.VersionsError as e:
        _refuse(e)
    if left:
        _die("the older install was moved aside and could not be removed "
             "whole", *left[:oi.SHOWN],
             f"The rest of it is gone. `{_PROG} uninstall --older-install` "
             f"again finishes it once these can be removed.")
    _out.put(f"older install removed: {old}")
    if where.is_symlink():
        _out.put(f"! {where} is a link that leads nowhere now: removing it "
                 f"is yours")


def cmd_compare_versions(args: argparse.Namespace) -> None:
    """`tjs compare-versions A B [--json] [--details] [--keep]`: two
    installed versions each run `tjs run` on a private copy of this
    project, and the files they wrote that differ
    (lib/compare_versions). The project is never written. Exit 0: no
    difference; 1: a difference; 2: refused (a version not installed,
    the same one twice), or a run failed: nothing is then shown as a
    comparison."""
    from pathlib import Path
    from taxjson.lib import compare_versions as cv
    from taxjson.pipeline.messages import _details, _step
    as_json = bool(args.json)
    try:
        doc = cv.compare(
            Path(args.dir), args.a, args.b, keep=args.keep,
            step=lambda t: _step(t, sys.stderr),
            say=lambda t: _out.show([t], sys.stderr))
    except cv.CompareVersionsError as e:
        _die_input(e.text, *e.details)
    except KeyboardInterrupt:
        _out.error("interrupted: nothing was compared",
                   prog=f"{_PROG} {cv.COMMAND}", file=sys.stderr,
                   details=["The run was stopped (its whole process "
                            "group) and the copy removed (but for a "
                            "--keep)."])
        raise SystemExit(130) from None
    if as_json:
        import json
        from taxjson.lib.json_contract import versioned
        _out.put(json.dumps(versioned(cv.json_doc(doc), "compare-versions"),
                            indent=2))
    if not doc["compared"]:
        head, details = cv.failure(doc)
        if as_json:
            # (the document says it: `failed`; the code is the contract)
            _out.error(head, prog=f"{_PROG} {cv.COMMAND}", file=sys.stderr)
            raise SystemExit(2)
        _die_input(head, *details)
    if not as_json:
        d = _out.Doc(exact=True, width_=0, live=True)
        for ln in cv.render(doc, details=_details(args)):
            d.line(ln)
    if doc["different"]:
        raise SystemExit(1)


def _register_default(sub: argparse._SubParsersAction) -> None:
    p_df = sub.add_parser(
        "default", allow_abbrev=False,
        help="The installed release every shell runs",
        description="Make the installed copy of vX.Y.Z the default: "
             "what `tjs` (and `taxjson`) in ~/.local/bin runs in every "
             "shell, from the next command on. Alone it shows the "
             "default (exit 1 when none is set). The release must be "
             "installed (`tjs install`) and still be its release: a "
             "copy that is not installed, or whose files were changed "
             "since (modified, moved), is refused, exit 2, as are dev "
             "(the development checkout: `tjs use dev`) and a channel's "
             "name. This taxjson's installer moves it (install.sh "
             "--default): the file `default` in the versions folder, "
             "written beside and renamed over, and the launcher scripts "
             "`tjs` and `taxjson` in ~/.local/bin, written only over "
             "nothing or a launcher (another program or an older "
             "install's link there refuses the move: nothing is "
             "changed; `tjs upgrade` converts an older install). No "
             "network. A shell switched with `tjs use` "
             "keeps its version. TAXJSON_VERSION is not read by this "
             "command.")
    p_df.add_argument("version", nargs="?", metavar="vX.Y.Z",
                      help="The installed release to make the default "
                           "(none: show it)")
    p_df.add_argument("--json", action="store_true",
                      help="Emit JSON instead of text")
    p_df.set_defaults(func=cmd_default)


def _register_upgrade(sub: argparse._SubParsersAction) -> None:
    p_up = sub.add_parser(
        "upgrade", allow_abbrev=False,
        help="Move the default to the channel's newest release",
        description="Upgrade this machine's taxjson: read the releases, "
             "build the newer one as a copy beside the one in use, and "
             "make it the default (what `tjs` runs in every shell). "
             "Alone it follows the remembered channel (stable when none "
             "is remembered). stable, beta or latest: that channel, "
             "from now on. vX.Y.Z: exactly that release, now, forwards "
             "or backwards; the remembered channel stays. A channel "
             "never moves the default backwards. The copy that was the "
             "default stays installed: `tjs default vOLD` goes back, "
             "`tjs uninstall vOLD` removes it, `tjs compare-versions "
             "vOLD vNEW` shows what differs in a project. Nothing newer: "
             "said, exit 0. This taxjson's installer does the work "
             "(install.sh, from a private temporary copy): an install "
             "of the layout before the copies (one checkout in "
             "~/.local/share/taxjson) is converted by the same run, and "
             "its folder is left, untouched (`tjs uninstall "
             "--older-install` removes it when you ask). --dry-run reads the releases and "
             "says what would be done; nothing is built or changed. "
             "Needs the network (refused under TAXJSON_OFFLINE). "
             "TAXJSON_VERSION is not read by this command.")
    p_up.add_argument("version", nargs="?",
                      metavar="vX.Y.Z|stable|beta|latest",
                      help="A release to go to once, or the channel to "
                           "follow from now on (none: the remembered "
                           "channel)")
    p_up.add_argument("--dry-run", action="store_true",
                      help="Say what would be done; change nothing")
    p_up.set_defaults(func=cmd_upgrade)


def _register_uninstall(sub: argparse._SubParsersAction) -> None:
    p_un = sub.add_parser(
        "uninstall", allow_abbrev=False,
        help="Remove a release installed side by side",
        description="Delete the side-by-side copy of vX.Y.Z (its folder "
             "in the versions folder). Asked first on a terminal; "
             "refused on a pipe without --yes. Only a copy `tjs "
             "install` made is removed: never a "
             "path, a link, the default (`tjs default` another first), "
             "the copy running this command or the one this shell "
             "uses. The copy that runs the version commands for the "
             "others (the manager) is removed only when another "
             "installed release has them: the role moves to it first, "
             "said. --older-install removes, instead, the folder of an "
             "install of the layout before the copies "
             "(~/.local/share/taxjson, or TAXJSON_DIR), which `tjs "
             "upgrade` converts and leaves untouched: refused while a "
             "tjs on PATH, the manager or a running process still leads "
             "into it; it shows what the folder holds beside the "
             "release's own files, then asks. Anything else that starts "
             "that install by its path stops working. TAXJSON_VERSION is "
             "not read by this command.")
    p_un.add_argument("version", nargs="?", metavar="vX.Y.Z",
                      help="The side-by-side copy to delete")
    p_un.add_argument("--older-install", action="store_true",
                      help="Remove the folder of an install made before "
                           "the copies, which `tjs upgrade` converted and "
                           "left (shown first, then asked)")
    p_un.add_argument("--yes", action="store_true",
                      help="Delete without asking. With --older-install "
                           "the checks and the page are never skipped, "
                           "and where the page names commits of the "
                           "folder's own, a stash, a git operation under "
                           "way, a linked work tree, or anything that "
                           "could not be looked at, the question is asked "
                           "on a terminal all the same")
    p_un.set_defaults(func=cmd_uninstall)


def register(sub: argparse._SubParsersAction) -> None:
    """This group's commands, for the `tjs` parser."""
    p_cv = sub.add_parser(
        "compare-versions", allow_abbrev=False,
        help="Run two installed releases on a copy; what differs",
        description="Run two installed versions on a copy of this "
             "project and show which files of their runs differ (`tjs "
             "compare` is another command: this project's reports "
             "against an earlier run's). A and "
             "B: an installed release vX.Y.Z (`tjs install`), dev (the "
             "development checkout) or default (the tjs on PATH outside "
             "any `tjs use`). The project is copied to a private "
             "temporary folder without work/ and reports/; each version "
             "runs a full `tjs run` there, offline, with a private copy "
             "of the rate caches; then everything the two runs wrote "
             "is compared: reports/, the exports folder, and work/ but "
             "for what is no result (the dependency records, the "
             "fingerprints, the stamps a stage keeps of what it read, "
             "the stages' messages, caches and locks: the result counts "
             "them), the warnings and errors each run printed, and the "
             "input files a run wrote. A number is compared exactly (no "
             "tolerance), the lines and top-level keys that only date a "
             "file aside. Only what `tjs run` writes is compared: not a "
             "figure a command computes when it runs (tjs sum, tjs "
             "gains-cra, tjs t1135, tjs estimate, tjs form-export). "
             "Your project folder is never written, and the copy "
             "is removed at the end (--keep leaves it and says where). "
             "Exit 0: no difference; 1: a difference; 2: refused (a "
             "version not installed: `tjs install` is named; the same "
             "one twice), or a run failed: its errors are shown and "
             "nothing is presented as a comparison. The manager runs "
             "this command regardless of TAXJSON_VERSION or the "
             "release in use; run it alone on its command line.")
    p_cv.add_argument("a", metavar="A", help="The first version: vX.Y.Z, "
                                             "dev or default")
    p_cv.add_argument("b", metavar="B", help="The second version")
    p_cv.add_argument("--json", action="store_true",
                      help="Emit JSON instead of text")
    p_cv.add_argument("--keep", action="store_true",
                      help="Leave the temporary copy (both runs' work/ "
                           "and reports/) and print its path")
    p_cv.set_defaults(func=cmd_compare_versions)

    p_in = sub.add_parser(
        "install", allow_abbrev=False,
        help="Install another release beside this one",
        description="Install exactly the release vX.Y.Z side by side: a "
             "complete install in its own folder, "
             "~/.local/share/taxjson-versions/vX.Y.Z (or under "
             "TAXJSON_VERSIONS_DIR), with its own virtualenv from that "
             "release's own dependency locks. stable, beta or latest "
             "names that channel's release: it is read from the "
             "repository first and said, and the copy is that release. "
             "This taxjson's installer builds it (install.sh --add) "
             "through a mirror of the repository kept in the versions "
             "folder (.repo: the repository this install came from, its "
             "origin, or TAXJSON_REPO when the mirror is first made; "
             "another TAXJSON_REPO later is refused). Nothing else "
             "changes: no link in ~/.local/bin, no remembered channel, "
             "not the default. The copy is pinned to its version: an "
             "upgrade never changes it. --rebuild builds an installed "
             "release again in place, with the options given now "
             "(TAXJSON_EXTRAS, TAXJSON_PYTHON, TAXJSON_WITH_FETCH), else "
             "as it was built: what can refuse is asked first, then the "
             "copy's folder is moved aside, built again, and put back "
             "when the build fails (while it builds, that release does "
             "not run). Already "
             "installed: said, exit 0; an unknown release: exit 2; a "
             "build that fails: exit 1 and no folder left. Run it with "
             "`tjs use vX.Y.Z` or TAXJSON_VERSION=vX.Y.Z, or make it "
             "the default: `tjs default vX.Y.Z`; `tjs channels all` "
             "lists the releases. TAXJSON_VERSION is not read by this "
             "command.")
    p_in.add_argument("version", nargs="?", metavar="vX.Y.Z",
                      help="The release to install (or stable, beta, "
                           "latest: that channel's release)")
    p_in.add_argument("--rebuild", action="store_true",
                      help="Build an installed release again in place "
                           "(with TAXJSON_EXTRAS / TAXJSON_PYTHON / "
                           "TAXJSON_WITH_FETCH given now, else as it was "
                           "built)")
    p_in.set_defaults(func=cmd_install)

    p_vs = sub.add_parser(
        "versions", allow_abbrev=False,
        help="The releases installed side by side; the one in use",
        description="The installed copies (`tjs install`), one a line: "
             "`default` on the one every shell runs (`tjs default`), "
             "←in use on the one `tjs` runs in this shell, and ←stable, "
             "←beta, ←latest on the releases those channels named when "
             "this machine last read the repository (an install; `tjs "
             "channels` reads it now: this command never uses the "
             "network). Above them the default, the remembered channel, "
             "the development checkout and, when `tjs` on PATH is none "
             "of these, what it is. A copy that is not usable, a "
             "default that is not installed, a manager that is gone, or "
             "a TAXJSON_USE that PATH does not agree with, is a `! ` "
             "line. TAXJSON_VERSION is not read by this command.")
    p_vs.add_argument("--json", action="store_true",
                      help="Emit JSON instead of text")
    p_vs.set_defaults(func=cmd_versions)

    p_use = sub.add_parser(
        "use", allow_abbrev=False,
        help="Switch this shell to an installed release",
        description="Switch this shell to an installed version: vX.Y.Z "
             "(a side-by-side copy), dev (the development checkout), or "
             "nothing (back to the default). A program cannot change "
             "the shell that started it, so the switch is a shell "
             "function: add eval \"$(tjs use --init bash)\" (or zsh) "
             "to your profile once; `tjs use vX.Y.Z` then puts that "
             "copy's bin/ shims first on PATH (an earlier use removed) "
             "and sets TAXJSON_USE. Without the function nothing is "
             "switched: it says so, exit 2. A version that is not "
             "installed is refused, naming `tjs install`. For one "
             "command: TAXJSON_VERSION=vX.Y.Z tjs ... (not read by "
             "this command). " + ONE_COPY)
    p_use.add_argument("version", nargs="?", metavar="VERSION",
                       help="vX.Y.Z or dev (default: back to the "
                            "default tjs)")
    p_use.add_argument("--init", nargs="?", const="", default=None,
                       metavar="SHELL",
                       help="Print the shell function for bash or zsh "
                            "(default: $SHELL), to eval in your profile")
    p_use.add_argument("--emit", action="store_true",
                       help="Print the shell text that switches (what "
                            "the function evals)")
    p_use.set_defaults(func=cmd_use)

    _register_default(sub)
    _register_upgrade(sub)

    _register_uninstall(sub)
