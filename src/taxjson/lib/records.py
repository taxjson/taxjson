"""The records of what each work/ file was built from: one format, one hasher.

`tjs run` keeps a record per output (`<folder>/.deps/<name>.json`; a
report's in work/.deps/reports/): the hash of each declared input (or its
absence), of taxjson.toml, of the package and of the output itself
(pipeline/freshness decides on them). A cross-account wash pass's record
also holds what that pass read (`wash`: lib/report_model), so the views can
say a wash-adjusted file is stale after a `run --account`. The last run's
outputs are listed in work/.deps/run.json (pipeline/stage_table
`commit_run`), with what checked each account's gains for the loss rule
(lib/report_model `record_loss_checks`). A record of another format (an
older taxjson's) reads as no record: its output is built again (backlog
TJ-1804, TJ-4266). Whether a file is the bytes a run wrote (`vouched`) is
read from its own record, never from its name, and never through a link or
from a file that is not a regular one: `tjs clean` removes a run's file only
then (lib/clean, TJ-4973).
"""
import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from taxjson.lib.safe_write import keep_yours, on_publish, write_changed

DEPS_DIR = ".deps"
REPORTS_DIR = "reports"         # the project's reports/ (pipeline/run reports_dir)
RECORD_FORMAT = 2
RUN_FILE = "run.json"           # work/.deps/run.json: the last run's outputs
# A record's hash of the bytes a run's stage wrote, before that run completed
# (pipeline/freshness PENDING, `record_written`; the feature test pins it).
PENDING = "pending"
# What a record holds (`record_shape`): pipeline/freshness's fields
# (`_write_record`, `_OWN`), and lib/report_model's (WASH_FIELD,
# FULL_HISTORY_CHECK_FIELD; the feature test pins them).
_BUILT = ("out", "inputs", "config", "code")
RECORD_FIELDS = frozenset(("format", *_BUILT, PENDING, "wash", "loss_check"))
# What the last run's list holds (pipeline/stage_table `commit_run`; lib/
# report_model LOSS_CHECKS_FIELD, RATES_KEPT_FIELD: why that run kept an
# earlier run's rates, TJ-6184; RATES_LATE_FIELD: the rows of its books dated
# after the last published rate, TJ-6213; RATES_NOT_NOON_FIELD: those
# converted for want of a noon rate, TJ-6525): `run_list_shape`.
RUN_FIELDS = frozenset(("format", "instances", "loss_checks", "rates_kept", "rates_late",
                        "rates_not_noon"))
_HEX = re.compile(r"[0-9a-f]{64}\Z")


# work/.files_written: every file taxjson has in work/ and reports/, a line
# each (its folder and name, the sha256 of its bytes) under LIST_HEAD and the
# time a run last wrote it whole (`generated_at`, UTC). The one word on which `tjs
# run` takes a file that is not as listed for yours and moves it (pipeline/
# stage_table `keep_from_run`, TJ-6240), so it is there only while it is whole:
# a run begins it (`begin_keeping`), every writer adds to it before its file is
# in place (`list_written`), and one that cannot removes it. Beside the records
# and not among them: it outlives them, and holds what they could not.
LIST_FILE = ".files_written"
LIST_HEAD = ("The files taxjson wrote in work/ and reports/, as it wrote them: `tjs run` moves "
             "any other at one of its names to work/kept/. taxjson keeps this list.")


def _list_of(out: Path) -> Tuple[Path, str]:
    """The list a file of work/ or reports/ is in, and its name there."""
    if out.parent.name == REPORTS_DIR:
        return out.parent.parent / "work" / LIST_FILE, f"{REPORTS_DIR}/{out.name}"
    return out.parent / LIST_FILE, f"work/{out.name}"


def files_written(work: Path) -> Optional[Dict[str, List[str]]]:
    """The list of `work` (LIST_FILE): each file's hashes, the last one
    written last (more than one: written again since the last run ended; a
    write that was killed before its rename left the one before). None: no
    list, or something there that is no list as taxjson writes it."""
    got = read_regular(Path(work) / LIST_FILE, keep=True)
    if got.status != OK or got.data is None:
        return None
    try:
        head, *lines = [json.loads(ln) for ln in got.data.decode("ascii").splitlines()] or [None]
    except (ValueError, RecursionError):
        return None
    if head != LIST_HEAD or not got.data.endswith(b"\n"):
        return None
    out: Dict[str, List[str]] = {}
    for ln in lines:
        if ln == lines[0] and _list_time(ln):
            continue
        if not (isinstance(ln, dict) and len(ln) == 1):
            return None
        (name, digest), = ln.items()
        if not (isinstance(digest, str) and _HEX.match(digest)):
            return None
        out.setdefault(name, []).append(digest)
    return out


def _list_time(line: Any) -> Optional[str]:
    return line["generated_at"] if (isinstance(line, dict) and set(line) == {"generated_at"}
                                    and isinstance(line["generated_at"], str)) else None


def list_written_at(work: Path) -> Optional[str]:
    """When a run last wrote the list of `work` whole (UTC, as a holdings
    snapshot's `generated_at`), None when it does not say."""
    try:
        lines = (Path(work) / LIST_FILE).read_text(encoding="ascii").splitlines()
        return _list_time(json.loads(lines[1]))
    except (OSError, ValueError, IndexError, RecursionError):
        return None


def write_list(work: Path, files: Dict[str, List[str]]) -> None:
    """The list of `work` (`files_written`) written anew. OSError: it is not."""
    write_changed(Path(work) / LIST_FILE, "".join(json.dumps(ln) + "\n" for ln in [
        LIST_HEAD, {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        *({n: d} for n in sorted(files) for d in files[n])]))


def list_written(out: Path, digest: str) -> None:
    """`out`, about to be put in its place with the bytes `digest`, added to
    the list (`files_written`), when there is one. A line that cannot be
    written (a full disk) leaves a list that is not whole: it is removed, and
    no file is taken for yours until a run begins another."""
    lst, name = _list_of(Path(out))
    head = (json.dumps(LIST_HEAD) + "\n").encode()
    try:
        fd = os.open(lst, os.O_RDWR | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return
    except OSError:
        fd = -1
    line = (json.dumps({name: digest}) + "\n").encode()
    try:
        if fd >= 0:
            if os.read(fd, len(head)) != head:
                return                  # (a file of yours: the next run moves it)
            if _HEX.match(digest) and os.write(fd, line) == len(line):
                return
    except OSError:
        pass
    finally:
        if fd >= 0:
            os.close(fd)
    try:
        os.unlink(lst)
    except OSError:
        pass


# What names a row instance in run.json: its row, account, export group, .tt
# file and blend tag (pipeline/stage_table `commit_run`).
RUN_ID = ("row", "account", "broker", "tt", "tag")


def sha256_file(path: Path) -> Optional[str]:
    """The sha256 of a file's bytes, or None when it is absent or cannot be
    read (absent and unreadable both read as "not this content")."""
    try:
        with open(path, "rb") as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def record_path(out: Path) -> Path:
    """Where `out`'s record lives: `.deps/<name>.json` beside it; a
    report's in work/.deps/reports/ (reports/ holds only what a person
    reads: the comparison copies it, a golden book compares all of it)."""
    out = Path(out)
    if out.parent.name == REPORTS_DIR:
        return out.parent.parent / "work" / DEPS_DIR / REPORTS_DIR / (out.name + ".json")
    return out.parent / DEPS_DIR / (out.name + ".json")


def read_record(out: Path) -> Optional[Dict[str, Any]]:
    """`out`'s record, or None: none there, one that cannot be read, or one
    of another format."""
    try:
        rec = json.loads(record_path(out).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):  # (TJ-6185)
        return None
    return rec if isinstance(rec, dict) and rec.get("format") == RECORD_FORMAT else None


def write_record(out: Path, rec: Dict[str, Any]) -> None:
    """`out`'s record, when it changed (owner-only, never through a link)."""
    rp = record_path(out)
    rp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_changed(rp, json.dumps({**rec, "format": RECORD_FORMAT}, sort_keys=True) + "\n")


def _folders_ok(rp: Path) -> bool:
    """The records' folders on the way to the record `rp` (work/.deps/, and
    its reports/ for a report's) are real folders or not there yet: never
    a link (a record is never written through one) nor a file."""
    folders = [rp.parent]
    if rp.parent.name == REPORTS_DIR and rp.parent.parent.name == DEPS_DIR:
        folders.insert(0, rp.parent.parent)
    for f in folders:
        try:
            if not stat.S_ISDIR(os.lstat(f).st_mode):
                return False
        except FileNotFoundError:
            return True
        except OSError:
            return False
    return True


def note_written(out: Path, digest: Optional[str] = None) -> None:
    """taxjson just wrote `out`, a file of a project's work/ or reports/
    (lib/safe_write `noted`: every writer; a run's stage outputs also by
    pipeline/freshness `record_written`): the hash of its bytes noted in
    its record as PENDING, the rest of the record kept (TJ-5273, TJ-6186).
    So a file taxjson wrote, a book or a stage's notes beside it, a stamp,
    a command's verdicts, is known as its own by its bytes: `vouched` says
    OK, and `tjs clean` and the run's sweeps remove it only so. A run's
    commit takes a stage output's note as the completed run's `out`
    (pipeline/freshness `commit_records`), so the note is always of the
    bytes published last: one that wrote other bytes and then the record's
    `out` again notes those again (TJ-6209). Nothing is written when the
    note, or with none the record's `out`, holds those bytes already, or when
    a records' folder on the way is a link or no folder; a record that
    cannot be written (a full disk) is left: the file then reads as one
    taxjson has no record of. `digest`: the hash of the bytes the writer
    published (lib/safe_write `publish`); None: of the file at `out` (a
    stage's output, after its build: pipeline/freshness `record_written`).
    Something at the record's place that is no record (a file of yours, a
    link, a folder) is left as it is: no note then; an older taxjson's
    record there is replaced (`_older_record`)."""
    out = Path(out)
    if out.name == LIST_FILE:           # (it says what it is itself)
        return
    if digest is None:
        got = read_regular(out)
        if got.status != OK or got.digest is None:
            return
        digest = got.digest
    rp = record_path(out)
    rec: Dict[str, Any] = {}
    status = BAD
    try:
        if _folders_ok(rp):
            status, doc = read_strict(rp)
            if status == BAD and _older_record(rp):
                status, doc = OK, None      # (an older taxjson's record: replaced)
            rec = doc or {}
            if status == OK and rec.get(PENDING, rec.get("out")) == digest:
                return
    except OSError:
        pass
    # (listed whether or not its record can be written, TJ-6240)
    list_written(out, digest)
    if status not in (OK, ABSENT) or not digest:
        return
    try:
        write_record(out, {**rec, PENDING: digest})
    except OSError:
        pass


def remove_written(path: Path) -> bool:
    """`path`, a file of work/ or reports/ a step of the run no longer has a
    use for, removed with its record: only as taxjson wrote it, a file of
    yours there moved to work/kept/ first (lib/safe_write `keep_yours`,
    TJ-6241). True when one was removed; False when nothing was there, or
    nothing any more. OSError when it cannot be moved or removed."""
    path = Path(path)
    keep_yours(path)
    there = os.path.lexists(path)
    path.unlink(missing_ok=True)
    drop_note(path)                     # (its writer's note goes with it: TJ-6186)
    return there


def note_only(rp: Path) -> bool:
    """The record at `rp` reads as a record (`read_strict`) holding the
    note alone of the bytes a writer published (PENDING): no stage's built
    output, no wash pass's or full-history check's field. Such a note says
    whose bytes a file holds, never that its name is taxjson's: a command
    saves its CSV at any name you give it (TJ-6186)."""
    status, doc = read_strict(rp)
    return status == OK and doc is not None and set(doc) <= {"format", PENDING}


def drop_note(out: Path) -> None:
    """`out` is gone (a step renamed or removed a file it had written: the
    staged book of pipeline/stages `_distributions_build`): its record goes
    with it, so no note outlives the file it was taken of (TJ-6186). A file
    still at `out`, or something at the record's place that is no record,
    is left."""
    out = Path(out)
    if os.path.lexists(out):
        return
    rp = record_path(out)
    try:
        if _folders_ok(rp) and read_strict(rp)[0] == OK:
            os.unlink(rp)
    except OSError:
        pass


def drop_gone_notes(work: Path) -> None:
    """Each note (`note_only`) in the records' folders of `work` whose file
    is gone, removed (`drop_note`): a step that removes a file it wrote
    with no word to its record (a stale parse's notes, an earlier
    holdings file, a radar no longer written) leaves none once a run
    completes (pipeline/stage_table `commit_run`, TJ-6186)."""
    deps = Path(work) / DEPS_DIR
    for folder, place in ((deps, Path(work)),
                          (deps / REPORTS_DIR, Path(work).parent / REPORTS_DIR)):
        try:
            if not stat.S_ISDIR(os.lstat(folder).st_mode):
                continue
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for n in names:
            out = place / n[:-len(".json")]
            if (n.endswith(".json") and n != RUN_FILE and not os.path.lexists(out)
                    and note_only(folder / n)):
                drop_note(out)


def _older_record(rp: Path) -> bool:
    """`rp` holds a record of an older taxjson's format, which a note
    replaces: an earlier format's number (TJ-4266) on a record, its fields
    as a record of this format holds them (`record_shape`). JSON of no
    record's shape (a format no taxjson wrote, an older one's without its
    fields, a format alone) is a file of yours, never written over."""
    got = read_regular(rp, keep=True)
    if got.status != OK or got.data is None:
        return False
    try:
        doc = json.loads(got.data.decode("utf-8"))
    except (ValueError, RecursionError):
        return False
    fmt = doc.get("format") if isinstance(doc, dict) else None
    return (type(fmt) is int and 1 <= fmt < RECORD_FORMAT
            and record_shape({**doc, "format": RECORD_FORMAT}))


def older_record(path: Path) -> bool:
    """`path`'s record is an older taxjson's (`_older_record`), which a note
    replaces: no record of this taxjson's, as `vouched` reads it (BAD), but
    said as none (pipeline/stage_table `aside_why`, TJ-6212)."""
    return _older_record(record_path(Path(path)))


# Every file a writer publishes into a project's work/ or reports/ is noted
# so (lib/safe_write `noted`, which cannot import this module: TJ-6186).
on_publish(note_written)


def set_record_field(out: Path, key: str, value: Any) -> None:
    """One field of `out`'s record set, the rest kept (a record that is not
    there is begun with it alone: no `code`, so it vouches for nothing)."""
    rec = read_record(out) or {}
    if rec.get(key) == value and rec:
        return
    rec[key] = value
    write_record(out, rec)


class Read(NamedTuple):
    """A file read as `vouched` reads one (`read_regular`): what it is
    (`status`: OK, ABSENT, LINK, SPECIAL, UNREADABLE), its bytes' sha256
    (`digest`) and, when asked for, its bytes (`data`)."""
    status: str
    digest: Optional[str] = None
    data: Optional[bytes] = None


# What `vouched` says of a file: the run wrote these bytes (OK), its record
# holds others (CHANGED), it has no record or one holding no hash (NONE),
# what is at the record's place is no record a run writes (BAD: another
# format or shape, a link, a folder, a records' folder that is a link), the
# file is a link (LINK), no regular file (SPECIAL: a folder, a pipe, a
# device), it or its record cannot be read (UNREADABLE), it is not there
# (ABSENT); asked for a completed run's bytes, only a run's note holds them
# (STOPPED).
OK, CHANGED, NONE, BAD, STOPPED = "ok", "changed", "none", "bad-record", "stopped"
LINK, SPECIAL, UNREADABLE, ABSENT = "link", "special", "unreadable", "absent"


def read_regular(path: Path, *, keep: bool = False) -> Read:
    """`path` read as a regular file only (TJ-4973): never through a link at
    its place (LINK), never a folder, a pipe or a device (SPECIAL: nothing
    is opened that could block), and only the file the one lstat saw (else
    SPECIAL). Its bytes kept when `keep`."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return Read(ABSENT)
    except OSError:
        return Read(UNREADABLE)
    if stat.S_ISLNK(st.st_mode):
        return Read(LINK)
    if not stat.S_ISREG(st.st_mode):
        return Read(SPECIAL)
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_CLOEXEC", 0))
    try:
        fd = os.open(path, flags)
    except (FileNotFoundError, NotADirectoryError):
        return Read(ABSENT)
    except OSError:
        return Read(UNREADABLE)
    h, chunks = hashlib.sha256(), []
    try:
        fs = os.fstat(fd)
        if not stat.S_ISREG(fs.st_mode) or (fs.st_dev, fs.st_ino) != (st.st_dev, st.st_ino):
            return Read(SPECIAL)
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            h.update(chunk)
            if keep:
                chunks.append(chunk)
    except OSError:
        return Read(UNREADABLE)
    finally:
        os.close(fd)
    return Read(OK, h.hexdigest(), b"".join(chunks) if keep else None)


def record_shape(doc: Any) -> bool:
    """`doc` is a record as a run writes one (pipeline/freshness, lib/
    report_model): an object of this format holding RECORD_FIELDS only, and
    one of them at least: a built output's (`out`, `inputs`, `config`,
    `code`, all four, each of its kind), the note of the bytes a run's
    stage wrote (PENDING), a wash pass's or a full-history check's field;
    each hash a sha256."""
    if (not isinstance(doc, dict) or type(doc.get("format")) is not int
            or doc["format"] != RECORD_FORMAT or not set(doc) <= RECORD_FIELDS
            or len(doc) < 2):
        return False
    if PENDING in doc and not (isinstance(doc[PENDING], str) and _HEX.match(doc[PENDING])):
        return False
    if not (_wash_shape(doc.get("wash")) and _check_shape(doc.get("loss_check"))
            and None not in (doc.get("wash", ""), doc.get("loss_check", ""))):
        return False
    built = [k for k in _BUILT if k in doc]
    if not built:
        return True
    return len(built) == len(_BUILT) and _built_shape(doc)


def _fingerprint_shape(v: Any) -> bool:
    """A file's size, time and hash as lib/report_model `_fingerprint` takes
    them (null: no such file)."""
    return v is None or (isinstance(v, dict) and set(v) == {"size", "mtime_ns", "sha256"}
                         and type(v["size"]) is int and type(v["mtime_ns"]) is int
                         and isinstance(v["sha256"], str) and bool(_HEX.match(v["sha256"])))


def _wash_shape(v: Any) -> bool:
    """What a wash pass read, as lib/report_model `record_wash_inputs` writes
    it (`books`: none in an earlier release's), or none (TJ-6187)."""
    return v is None or (
        isinstance(v, dict) and set(v) | {"books"} == {"blend", "wash", "inputs", "books"}
        and isinstance(v["blend"], str) and _fingerprint_shape(v["wash"])
        and isinstance(v["inputs"], dict)
        and all(isinstance(k, str) and _fingerprint_shape(f) for k, f in v["inputs"].items())
        and isinstance(v.get("books", []), list)
        and all(isinstance(b, str) for b in v.get("books", [])))


def _check_shape(v: Any) -> bool:
    """A full-history file's check, as lib/report_model
    `record_full_history_check` writes it, or none (TJ-6187)."""
    return v is None or (isinstance(v, dict) and set(v) == {"check", "of"}
                         and isinstance(v["check"], str) and _fingerprint_shape(v["of"]))


def _checks_shape(v: Any) -> bool:
    """The checks of a run's passes, as lib/report_model `record_loss_checks`
    writes them: taxjson.toml's hash, the accounts' kinds, and each account's
    tax-year file with its check (TJ-6187)."""
    if v == {}:
        return True
    if not (isinstance(v, dict) and set(v) == {"config", "kinds", "accounts"}
            and (v["config"] is None or isinstance(v["config"], str))
            and isinstance(v["kinds"], dict) and isinstance(v["accounts"], dict)):
        return False
    return (all(isinstance(k, dict) and set(k) <= {"taxable", "crypto", "country"}
                for k in v["kinds"].values())
            and all(isinstance(a, dict) and set(a) <= {"tax_year", "no_inputs_in"}
                    and isinstance(a.get("tax_year"), dict)
                    and set(a["tax_year"]) == {"file", "check"}
                    for a in v["accounts"].values()))


def _instance_shape(rel: Any, ident: Any) -> bool:
    """An entry of the last run's list, as pipeline/stage_table `commit_run`
    writes it: a file of the run's own (`run_listed`) and what names its
    instance (RUN_ID, its row at least; TJ-6187)."""
    return (run_listed(rel) and isinstance(ident, dict) and set(ident) <= set(RUN_ID)
            and isinstance(ident.get("row"), str)
            and all(x is None or isinstance(x, str) for x in ident.values()))


def _built_shape(doc: Dict[str, Any]) -> bool:
    """A record's built output's fields (`out`, `inputs`, `config`,
    `code`), each of its kind; each hash a sha256."""
    out, inputs, config, code = (doc.get(k) for k in _BUILT)
    return ((out is None or (isinstance(out, str) and bool(_HEX.match(out))))
            and isinstance(inputs, dict)
            and all(isinstance(k, str) and (v is None or isinstance(v, str))
                    for k, v in inputs.items())
            and (config is None or isinstance(config, str))
            and isinstance(code, str))


def run_list_shape(doc: Any) -> bool:
    """`doc` is the last run's list (RUN_FILE) as a run writes it: this
    format, RUN_FIELDS only, and the list (pipeline/stage_table
    `commit_run`: its instances an object of objects), the checks of the
    run's passes (lib/report_model `record_loss_checks`: an object; a run
    that stopped after its passes writes them alone), or both (TJ-4973);
    beside the list, why the run that wrote it kept an earlier run's rates
    (`rates_kept`: text, TJ-6184) and the rows of its books dated after the
    last published rate (`rates_late`: an object, lib/report_model
    `rates_late`, TJ-6213) or converted for want of a noon rate
    (`rates_not_noon`: another, `rates_not_noon`, TJ-6525)."""
    if not (isinstance(doc, dict) and type(doc.get("format")) is int
            and doc["format"] == RECORD_FORMAT and set(doc) <= RUN_FIELDS
            and ("instances" in doc or "loss_checks" in doc)
            and not ({"rates_kept", "rates_late", "rates_not_noon"} & set(doc)
                     and "instances" not in doc)):
        return False
    listed = doc.get("instances", {})
    return (isinstance(listed, dict)
            and all(_instance_shape(k, v) for k, v in listed.items())
            and ("loss_checks" not in doc or _checks_shape(doc["loss_checks"]))
            and isinstance(doc.get("rates_kept", ""), str)
            and isinstance(doc.get("rates_late", {}), dict)
            and isinstance(doc.get("rates_not_noon", {}), dict))


def read_strict(rp: Path, shape: Any = record_shape) -> Tuple[str, Optional[Dict[str, Any]]]:
    """The file `rp` read as a record (`shape`: `record_shape`, or
    `run_list_shape` for the last run's list): (OK, it), (ABSENT, None),
    (UNREADABLE, None), or (BAD, None) for anything else at its place: a
    link, a folder, a pipe, bytes that are no JSON object of that shape
    (JSON nested too deeply to read too)."""
    got = read_regular(rp, keep=True)
    if got.status in (ABSENT, UNREADABLE):
        return got.status, None
    if got.status != OK or got.data is None:
        return BAD, None
    try:
        doc = json.loads(got.data.decode("utf-8"))
    except (ValueError, RecursionError):    # (a deeply nested file: TJ-4973)
        return BAD, None
    return (OK, doc) if shape(doc) else (BAD, None)


def _real_folders(rp: Path) -> bool:
    """The folders between a work/ and the record `rp` (work/.deps/, and its
    reports/ for a report's) are real folders, no link among them."""
    folders = [rp.parent]
    if rp.parent.name == REPORTS_DIR and rp.parent.parent.name == DEPS_DIR:
        folders.append(rp.parent.parent)
    try:
        return all(stat.S_ISDIR(os.lstat(f).st_mode) for f in folders)
    except OSError:
        return False


def strict_record(out: Path) -> Tuple[str, Optional[Dict[str, Any]]]:
    """`out`'s record as `vouched` reads it (`read_strict` at `record_path`):
    BAD too when a records' folder on the way is a link or no folder."""
    rp = record_path(out)
    if not _real_folders(rp):
        return (ABSENT if not os.path.lexists(rp.parent) else BAD), None
    return read_strict(rp)


def record_hashes(doc: Dict[str, Any]) -> Tuple[str, ...]:
    """The hashes of bytes a run wrote that a record holds: a completed
    run's (`out`), a run's note of what its stage wrote (PENDING)."""
    return tuple(h for h in (doc.get("out"), doc.get(PENDING)) if isinstance(h, str))


def vouched(path: Path, *, completed: bool = False) -> str:
    """Whether a run wrote `path` as it is now, by its own record and
    nothing else (TJ-4973): OK when the record (`strict_record`) holds the
    hash of its bytes, as a completed run's (`out`) or as a run's note of
    what its stage wrote (PENDING); else why not: CHANGED (other bytes),
    NONE (no record, or none holding a hash), BAD (no record a run writes
    at its place), LINK, SPECIAL, UNREADABLE (it or its record: never
    taken for an edit), ABSENT. `completed`: STOPPED when only the note
    holds them (no completed run's `out`, or one of other bytes), as a run
    that stopped leaves it and as an older taxjson noted the edited bytes it
    kept after a failed refresh (the rates file: a refresh that fails keeps
    only the completed run's, TJ-6188). lib/clean `_unproven` reads it."""
    got = read_regular(path)
    if got.status != OK:
        return got.status
    rs, rec = strict_record(path)
    if rs != OK or rec is None:
        return NONE if rs == ABSENT else rs
    hashes = record_hashes(rec)
    if not hashes:
        return NONE
    if got.digest not in hashes:
        return CHANGED
    return STOPPED if completed and got.digest != rec.get("out") else OK


def run_listed(rel: object) -> bool:
    """Whether `rel` (a key of run.json's instances) names a file of the run's
    own: in work/ or reports/, relative, with no `..` (a damaged list never
    names an input or taxjson.toml)."""
    if not isinstance(rel, str):
        return False
    parts = rel.split("/")
    return parts[0] in ("work", "reports") and len(parts) > 1 and all(
        p not in ("", ".", "..") for p in parts)


def run_doc(work: Path) -> Dict[str, Any]:
    """work/.deps/run.json (the last run's list and the checks of its
    passes), read one way for every use (TJ-6185): as a regular file only
    (`read_regular`: a link at its place, a folder or a pipe is none), JSON
    nested too deeply or of another format is none; {} for none. The sweep
    (`run_instances`, pipeline/stage_table `last_run`), the run's carrying of
    the checks (`commit_run`, lib/report_model `record_loss_checks`) and the
    filing checks read it so: a link never lends a list to any of them."""
    run = read_regular(Path(work) / DEPS_DIR / RUN_FILE, keep=True)
    if run.status != OK or run.data is None:
        return {}               # (none there, unreadable, a link: no list)
    try:
        doc = json.loads(run.data.decode("utf-8"))
    except (ValueError, RecursionError):    # (JSON nested too deeply too)
        return {}
    return doc if isinstance(doc, dict) and doc.get("format") == RECORD_FORMAT else {}


def run_instances(work: Path, doc: Optional[Dict[str, Any]] = None
                  ) -> Optional[Dict[str, Optional[Dict[str, Optional[str]]]]]:
    """The row instances work/.deps/run.json lists (`run_doc`; `doc`, when
    given, read already), by output relative to the project (`run_listed`),
    each by its RUN_ID fields: the one reader of the list, the sweep's
    (pipeline/stage_table `last_run`) and the filing checks' (lib/report_model
    `unlisted_books`, `wash_written`). An entry of another shape (not an
    object, its row not text, a field neither text nor null) is None: it
    lists nothing. None when there is no list: none there, one `run_doc`
    reads as none, or one with no instances (TJ-6185). lib/clean `known`
    reads it too."""
    got = (run_doc(work) if doc is None else doc).get("instances")
    if not isinstance(got, dict):
        return None
    out: Dict[str, Optional[Dict[str, Optional[str]]]] = {}
    for k, v in got.items():
        if not run_listed(k):
            continue
        ident = {f: v.get(f) for f in RUN_ID} if isinstance(v, dict) else None
        out[k] = ident if ident is not None and isinstance(ident["row"], str) and all(
            x is None or isinstance(x, str) for x in ident.values()) else None
    return out


def name_part(v: object) -> bool:
    """`v` (an account, a broker group, a .tt file, a tag) can be one part
    of a file name: text with no folder separator, not `.` or `..`
    (pipeline/stage_table `derived`)."""
    return (isinstance(v, str) and v not in ("", ".", "..")
            and not any(c in v for c in "/\\\0"))


def lists_book(ident: Any, account: str, rows: Tuple[str, ...]) -> bool:
    """Whether `ident` (an entry of `run_instances`) names the book of
    `account` that one of `rows` writes (the stage table's account rows
    `{work}/{a}<suffix>`), as the sweep takes an instance (pipeline/
    stage_table `derived`; a test of the books no run lists holds the two
    together): the row one of them, the account the book's, the blend tag
    one part of a file name, and no export group or .tt file (an account row
    is per account: the run lists none). Anything else names no book of it
    (TJ-6185)."""
    return (isinstance(ident, dict) and ident.get("row") in rows
            and name_part(account) and ident.get("account") == account
            and ident.get("broker") is None and ident.get("tt") is None
            and (ident.get("tag") is None or name_part(ident.get("tag"))))


def lists_conversion(ident: Any, name: str) -> bool:
    """Whether `ident` (an entry of `run_instances`) names the work/ file
    `name` as a .tt file's conversion (the `tt` row: `<a>_tt_<stem>.json`,
    lib/pipeline `tt_json_path`), as the sweep takes it (`derived`): such a
    file is never an account's book, whatever its name ends with (a `.tt`
    file named `gains.tt` makes `<a>_tt_gains.json`, TJ-6185)."""
    if not (isinstance(ident, dict) and ident.get("row") == "tt"):
        return False
    a, tt = ident.get("account"), ident.get("tt")
    return (name_part(a) and name_part(tt) and ident.get("broker") is None
            and (ident.get("tag") is None or name_part(ident.get("tag")))
            and name == f"{a}_tt_{Path(str(tt)).stem}.json")
