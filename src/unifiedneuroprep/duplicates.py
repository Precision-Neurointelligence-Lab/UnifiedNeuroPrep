"""Duplicate scans over the whole dataset, found by the pre-flight of every route (lab pipeline lessons 164, 199, 203).

An archive can deliver one scan twice: a second upload under a new image ID, one image converted twice, a copied
"split" series, or a visit filed under a second subject (in the source pipeline one subject's only session was a byte
copy of another subject's scan, found only after delivery). Every result then counts the scan twice, and the copies
look perfectly reproducible. The plan compares the route's main files and the T1w of every visit of the dataset:

  fMRI   BOLD of [fmri].task + T1w          DWI    *_dwi images + T1w
  FLAIR  every FLAIR candidate + T1w        EEG    every *_eeg data file, by bytes (BrainVision .eeg named by
                                                   DataFile=, EEGLAB .fdt else the .set, MFF signal1.bin, else the file)

NIfTI images are compared by voxel data (header dimensions, data type and voxel size, then the first 4 MB after the
leading zero bytes, every voxel byte only for candidates), other files by bytes (extension and size, then the same).
Files without any non-zero byte have no scan content and are not compared. Digests are cached per file (while size and
modification time stay the same) in <output>/<route>/preflight_digest_cache.jsonl, so a later plan reads only new
files; a file linked twice (symlinks) is one file.

Every hit is listed in <output>/<route>/duplicates.tsv (action, level, code, file, kept file) and preflight.tsv:
  duplicate_run              WARN  exclude  a main file equal to an earlier run of its visit: the earlier run is kept,
                                            the copy is never processed (fMRI: the visit's BIDS filter keeps the other
                                            runs; DWI: a QSIPrep BIDS filter on the run entity; EEG: the recording is
                                            skipped). FLAIR: the visit reads one image only, so this is a note
  duplicate_scan_session     WARN  exclude  a main file equal to a scan of an earlier session of the subject: as above
  duplicate_session          WARN  exclude  every main file and T1w of the visit (or every main file) is a copy: the
                                            visit is left out (left_out.tsv category duplicate_run)
  duplicate_t1w_run          WARN  note     identical T1w runs of one visit (they average to the same image)
  duplicate_t1w_session      ERROR decide   a T1w equal to another session's T1w while the main data differ: whose
                                            anatomy is it? The route stops for a person
  duplicate_scan_subject     ERROR decide   the same data under several subjects: which subject owns it is never
                                            guessed. The route stops for a person
  duplicate_run_unfilterable ERROR decide   a copy no BIDS filter can leave out (a run without run entity, or a kept
                                            file with the same run number): the route stops for a person
  duplicate_not_read         INFO  note     a copy only in files the route does not read (another EEG format of the
                                            same recording, a FLAIR candidate that is not chosen, the T1w of a visit
                                            without the route's data): recorded, no stop
  same_acquisition           WARN  note     same SeriesNumber and AcquisitionTime as another run, different data: look
                                            at both (a split or partial copy?)
A person decides in [execution].duplicate_decisions (default <output>/duplicate_decisions.tsv; columns file, decision
exclude|keep, reason, decided_by, date; file = the file name or its path); a group is resolved when at most one copy
is undecided (that one is kept), then the plan runs again. [execution].duplicate_check = false turns the check off.
Left-out copies never reach a downstream table: they are not processed, outputs an earlier run made from them are set
aside (fMRI) and excluded visits leave the package.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import zlib

from .preflight import STOP_CODES, Finding, inherited_metadata, _voxel_layout

PREFIX = 4 << 20            # bytes compared first; every byte only when these agree
ROUTES = ("fmri", "dwi", "flair", "eeg")
TABLE = "duplicates.tsv"
CACHE = "preflight_digest_cache.jsonl"
SET_ASIDE = "duplicates_set_aside"
TABLE_FIELDS = ("action", "level", "code", "participant_id", "session_id", "kind", "file", "kept_file",
                "visit_out", "detail")
DECISION_FIELDS = ("file", "decision", "reason", "decided_by", "date")
# Codes summarized in one line of the plan (same_acquisition stays a warning of its own: look at both runs).
CODES = frozenset({"duplicate_run", "duplicate_scan_session", "duplicate_session", "duplicate_t1w_run",
                   "duplicate_not_read"}) | STOP_CODES
MAIN_KIND = {"fmri": "bold", "dwi": "dwi", "flair": "FLAIR", "eeg": "eeg"}
_NAT = re.compile(r"(\d+)")
_RUN = re.compile(r"_run-([0-9]+)(?=_)")
_RUN_PART = re.compile(r"_(?:echo|part)-[A-Za-z0-9]+")


def natural(text) -> list:
    return [int(part) if part.isdigit() else part for part in _NAT.split(str(text))]


def is_nifti(path) -> bool:
    return str(path).endswith((".nii", ".nii.gz"))


def _open(path):
    return gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")


def scan_key(path) -> tuple:
    """(comparison key, data offset): NIfTI = header dimensions, data type and voxel sizes; other files = extension
    and size. (None, 0) when the file cannot be read."""
    if is_nifti(path):
        layout = _voxel_layout(Path(path))
        return (("nii",) + tuple(layout[:3]), layout[3]) if layout else (None, 0)
    try:
        return ("file", "".join(Path(path).suffixes[-2:]).lower(), os.path.getsize(path)), 0
    except OSError:
        return None, 0


def content_digest(path, offset: int, limit: int | None = None) -> str | None:
    """SHA-1 of the data from `offset`: every byte (limit None), or `limit` bytes after the leading zero bytes (defaced
    or padded images often start with megabytes of zeros; their count is part of the digest). None on a read error
    and for data without any non-zero byte (no scan content: never a copy of another scan)."""
    digest = hashlib.sha1()
    try:
        with _open(path) as stream:
            stream.read(offset)
            if limit is not None:
                zeros = 0
                while True:
                    chunk = stream.read(1 << 20)
                    if not chunk or chunk.strip(b"\0"):
                        break
                    zeros += len(chunk)
                if not chunk:
                    return None
                digest.update(str(zeros).encode())
                left = limit
                while chunk and left > 0:
                    digest.update(chunk[:left])
                    left -= len(chunk[:left])
                    chunk = stream.read(min(1 << 22, left)) if left > 0 else b""
            else:
                while True:
                    chunk = stream.read(1 << 22)
                    if not chunk:
                        break
                    digest.update(chunk)
    except (OSError, EOFError, zlib.error):
        return None
    return digest.hexdigest()


def _tuple(value):
    """JSON lists back to (nested) tuples."""
    return tuple(_tuple(item) for item in value) if isinstance(value, list) else value


class DigestCache:
    """Key / prefix / full digests per file, reused while size and modification time stay the same (JSON lines)."""

    def __init__(self, path: Path | str | None = None, *, read_only: bool = False):
        self.path, self.entries, self.dirty = (Path(path) if path else None), {}, False
        self.read_only = read_only   # read-only callers use the digests but never write the file
        if self.path and self.path.is_file():
            try:
                with self.path.open(encoding="utf-8") as stream:
                    for line in stream:
                        entry = json.loads(line)
                        self.entries[entry["p"]] = entry
            except (OSError, ValueError, KeyError, TypeError):
                self.entries = {}

    def get(self, path, what: str, compute):
        path = str(path)
        try:
            stat = os.stat(path)
        except OSError:
            return compute()
        signature = [stat.st_size, stat.st_mtime_ns]
        entry = self.entries.get(path)
        if not entry or entry.get("sig") != signature:
            entry = self.entries[path] = {"p": path, "sig": signature}
        if what not in entry:
            value = compute()
            entry[what] = list(value) if isinstance(value, tuple) else value
            self.dirty = True
        return _tuple(entry[what])

    def save(self) -> None:
        if not (self.path and self.dirty) or self.read_only:
            return
        from .locks import temporary_path
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = temporary_path(self.path)
            with temporary.open("w", encoding="utf-8") as stream:
                for entry in self.entries.values():
                    stream.write(json.dumps(entry) + "\n")
            temporary.replace(self.path)
            self.dirty = False
        except OSError:
            pass  # a cache that cannot be written only costs reading time


def read_decisions(path: Path | str | None) -> dict[str, str]:
    """{file name: "exclude" | "keep"} of a decisions table (columns file, decision, reason, decided_by, date; `file`
    may be a path: its name is used). {} without the file."""
    result: dict[str, str] = {}
    if not path or not os.path.isfile(path):
        return result
    with open(path, newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            name = os.path.basename(str(row.get("file") or "").strip())
            decision = str(row.get("decision") or "").strip().lower()
            if name and decision in ("exclude", "keep"):
                result[name] = decision
    return result


def _clusters(items: list, cache: DigestCache) -> list[list[int]]:
    """Groups (>= 2) of item indices with identical data, each sorted by subject, session and file name."""
    key = {}
    for index, item in enumerate(items):
        found, offset = cache.get(item[0], "key", lambda path=item[0]: scan_key(path))
        if found is not None:
            key[index] = (found, offset)
    by_key: dict = {}
    for index, (found, _) in key.items():
        by_key.setdefault(found, []).append(index)
    out: list[set] = []
    for group in by_key.values():
        if len(group) < 2:
            continue
        real: dict[str, list[int]] = {}
        for index in group:   # the same file linked twice: identical without reading it
            real.setdefault(os.path.realpath(str(items[index][0])), []).append(index)
        representatives = [members[0] for members in real.values()]
        prefix: dict = {}
        for index in representatives if len(representatives) > 1 else []:
            digest = cache.get(items[index][0], "prefix",
                               lambda index=index: content_digest(items[index][0], key[index][1], PREFIX))
            if digest is not None:
                prefix.setdefault(digest, []).append(index)
        full: dict = {}
        for same in prefix.values():
            for index in same if len(same) > 1 else []:
                digest = cache.get(items[index][0], "full",
                                   lambda index=index: content_digest(items[index][0], key[index][1]))
                if digest is not None:
                    full.setdefault(digest, []).append(index)
        merged = [members for members in real.values() if len(members) > 1]
        for same in full.values():
            if len(same) > 1:
                merged.append(sorted(j for i in same for j in real[os.path.realpath(str(items[i][0]))]))
        for members in merged:   # a linked file that is also a copy of another file: one group
            members = set(members)
            for other in [other for other in out if other & members]:
                members |= other
                out.remove(other)
            out.append(members)
    return [sorted(group, key=lambda i: (natural(items[i][1]), natural(items[i][2]), natural(Path(items[i][0]).name)))
            for group in out]


def _row(items, index, level, code, keep, action, detail) -> dict:
    path, subject, session, kind = items[index]
    return {"level": level, "code": code, "path": str(path), "kind": kind, "sub": subject, "ses": session,
            "keep": str(items[keep][0]) if keep is not None else "", "action": action, "detail": detail}


def dataset_duplicates(items, main_kinds, decisions: dict | None = None, meta=None, cache=None) -> list[dict]:
    """Hits over the whole dataset (see the module text). items: [(path, subject, session, kind)], kind "T1w" or a
    main kind; meta: path -> sidecar dict (same_acquisition per visit, main files); cache: DigestCache or a path.
    Rows: level, code, path, kind, sub, ses, keep (path of the kept copy), action (exclude / decide / note / keep),
    detail."""
    decisions = decisions or {}
    cache = cache if isinstance(cache, DigestCache) else DigestCache(cache)
    items = [(Path(path), str(subject), str(session), str(kind)) for path, subject, session, kind in items]
    out: list[dict] = []
    for group in _clusters(items, cache):
        names = ", ".join(items[i][0].name for i in group)
        subjects = {items[i][1] for i in group}
        decided = {i: decisions.get(items[i][0].name) for i in group}
        if len(subjects) > 1:
            undecided = [i for i in group if decided[i] is None]
            for i in group:
                if decided[i] == "exclude":
                    out.append(_row(items, i, "WARN", "duplicate_scan_subject", None, "exclude",
                                    f"same data under several subjects ({names}): excluded by a person's decision"))
                elif decided[i] == "keep" or len(undecided) <= 1:
                    why = "a person's decision" if decided[i] == "keep" else "the other copies are decided"
                    out.append(_row(items, i, "INFO", "duplicate_scan_subject", None, "keep",
                                    f"same data under several subjects ({names}): kept ({why})"))
                else:
                    out.append(_row(items, i, "ERROR", "duplicate_scan_subject", None, "decide",
                                    f"same data under several subjects ({names}): which subject owns the scan? A "
                                    "person decides (sidecar times, scanner, the subjects' other visits) and records "
                                    "it in the duplicate decisions table; never guessed"))
            continue
        candidates = [i for i in group if decided[i] != "exclude"]
        keep = candidates[0] if candidates else group[0]
        for i in group:
            if i == keep:
                continue
            same_visit = items[i][2] == items[keep][2]
            code = "duplicate_run" if same_visit else "duplicate_scan_session"
            kept = items[keep][0].name
            if decided[i] == "exclude":
                out.append(_row(items, i, "WARN", code, keep, "exclude",
                                f"same data as {kept}: excluded by a person's decision"))
            elif decided[i] == "keep":
                out.append(_row(items, i, "INFO", code, keep, "keep", f"same data as {kept}: kept by a person's "
                                                                       "decision"))
            elif items[i][3] in main_kinds:
                out.append(_row(items, i, "WARN", code, keep, "exclude",
                                f"same data as {kept}: keep {'the earlier run' if same_visit else 'the earlier session'}"
                                f"'s scan, this copy is left out"))
            elif same_visit:
                out.append(_row(items, i, "WARN", "duplicate_t1w_run", keep, "note",
                                f"same data as {kept} of the visit: identical T1w runs average to the same image "
                                "(no effect)"))
            else:
                out.append(_row(items, i, "ERROR", "duplicate_t1w_session", keep, "decide",
                                f"same data as {kept} ({items[keep][2] or 'no session'}) while the "
                                f"{'/'.join(sorted(main_kinds))} data of this visit differ: whose anatomy is it? A "
                                "person decides (exclude the visit, or keep it) in the duplicate decisions table"))
    if meta is not None:   # same SeriesNumber + AcquisitionTime, different data (per visit, main files)
        flagged = {row["path"] for row in out}
        seen: dict = {}
        for path, subject, session, kind in sorted(items, key=lambda item: natural(item[0].name)):
            if kind not in main_kinds or str(path) in flagged:
                continue
            values = meta(path) or {}
            series, time = values.get("SeriesNumber"), values.get("AcquisitionTime")
            if series is None or time in (None, "", "None"):
                continue
            earlier = seen.setdefault((subject, session, kind, str(series), str(time)), path)
            if earlier != path and _RUN_PART.sub("", earlier.name) != _RUN_PART.sub("", path.name):
                out.append({"level": "WARN", "code": "same_acquisition", "path": str(path), "kind": kind,
                            "sub": subject, "ses": session, "keep": "", "action": "note",
                            "detail": f"SeriesNumber {series} and AcquisitionTime {time} as {earlier.name}, but "
                                      "different data: a split or partial copy? look at both"})
    cache.save()
    return out


def session_actions(findings: list[dict], items, main_kinds) -> dict[tuple[str, str], str]:
    """{(subject, session): detail} of visits to leave out whole: the visit has main files, and every main file and
    every T1w of it is a copy of another session of the same subject. Their rows change in place: T1w rows become
    duplicate_session WARN rows (action exclude), main-file rows get the code duplicate_session."""
    per: dict = {}
    session_of = {}
    for path, subject, session, kind in items:
        per.setdefault((str(subject), str(session)), []).append((str(path), str(kind)))
        session_of[str(path)] = str(session)
    copies = {row["path"]: row for row in findings if row["code"] in ("duplicate_scan_session", "duplicate_t1w_session")
              and row["action"] in ("exclude", "decide")}
    out = {}
    for key, files in per.items():
        if any(kind in main_kinds for _, kind in files) and all(path in copies for path, _ in files):
            others = sorted({session_of.get(copies[path]["keep"], "?") or "?" for path, _ in files}, key=natural)
            out[key] = f"every scan of the visit is a copy of {', '.join(others)} of the same subject"
    for row in findings:
        if (row["sub"], row["ses"]) not in out:
            continue
        if row["code"] == "duplicate_t1w_session":
            row.update(level="WARN", code="duplicate_session", action="exclude",
                       detail=row["detail"].split(" while ")[0] + ": the whole visit is a copy, it is left out")
        elif row["code"] == "duplicate_scan_session":
            row["code"] = "duplicate_session"
    return out


def run_filter(names: list[str], dropped) -> tuple[list[str] | None, str]:
    """(sorted kept run numbers as strings, "") or (None, reason): the BIDS filter values that keep `names` minus
    `dropped`. Possible only when every file has a run entity and no kept file shares a run number with a copy."""
    dropped = set(dropped)
    if not dropped:
        return None, "nothing to leave out"
    runs = {name: _RUN.search(name) for name in names}
    if not all(runs.values()):
        return None, "a file without run entity: " + ", ".join(name for name in names if not runs[name])
    drop = {int(runs[name].group(1)) for name in names if name in dropped}
    keep = {int(runs[name].group(1)) for name in names if name not in dropped}
    both = sorted(drop & keep)
    if both:
        return None, f"run number(s) {both} are used by a copy and by a kept file"
    return [str(value) for value in sorted(keep)], ""


# ---------------------------------------------------------------- the route pre-flight


@dataclass
class DuplicateCheck:
    findings: list = field(default_factory=list)       # Finding rows for preflight.tsv
    rows: list = field(default_factory=list)           # duplicates.tsv rows
    visits_out: dict = field(default_factory=dict)     # (participant_id, session_id) -> reason


def decisions_path(project) -> Path:
    configured = getattr(project, "duplicate_decisions", None)
    return Path(configured) if configured else Path(project.output) / "duplicate_decisions.tsv"


def table_path(project, modality: str) -> Path:
    return Path(project.output) / modality / TABLE


def _nifti_files(folder: Path, pattern: str) -> list[Path]:
    return sorted(path for path in folder.glob(pattern) if path.name.endswith((".nii", ".nii.gz"))
                  and not path.name.startswith("."))


def _visit_folder(project, subject: str, session: str) -> Path:
    return project.bids / subject / session if session else project.bids / subject


def main_files(project, modality: str, subject: str, session: str) -> list[Path]:
    """The route's main images of one visit (fMRI: BOLD of [fmri].task; DWI; every FLAIR candidate)."""
    visit = _visit_folder(project, subject, session)
    if modality == "fmri":
        return _nifti_files(visit / "func", f"*_task-{project.fmri_task}_*bold.nii*")
    if modality == "dwi":
        return _nifti_files(visit / "dwi", "*_dwi.nii*")
    if modality == "flair":
        return _nifti_files(visit / "anat", "*_FLAIR.nii*")
    return []


def eeg_data_file(path: Path) -> Path:
    """The file that holds the samples of an EEG recording file."""
    low = path.name.lower()
    if low.endswith(".vhdr"):
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                found = re.match(r"\s*DataFile\s*=\s*(.+?)\s*$", line, re.I)
                if found and (path.parent / found.group(1)).is_file():
                    return path.parent / found.group(1)
        except OSError:
            pass
        return path.with_suffix(".eeg") if path.with_suffix(".eeg").is_file() else path
    if low.endswith(".set"):
        return path.with_suffix(".fdt") if path.with_suffix(".fdt").is_file() else path
    if low.endswith(".mff"):
        return path / "signal1.bin" if (path / "signal1.bin").is_file() else path
    return path


def _eeg_items(project, repo: Path | None):
    """(items, read data files, {data file: recording file}) of every *_eeg file of the dataset."""
    formats = (".vhdr", ".set", ".edf", ".bdf", ".fif", ".cnt", ".gdf", ".mff")
    read: list[Path] = []
    if repo is not None and (repo / "pipelines/eeg/generic/preprocess.py").is_file():
        from .eeg_preflight import _route
        route = _route(repo)
        formats = tuple(route.FORMATS)
        read = route.recordings(project.bids)
    items, back = [], {}
    for pattern in ("sub-*/eeg/*_eeg.*", "sub-*/ses-*/eeg/*_eeg.*"):
        for path in sorted(project.bids.glob(pattern)):
            if path.suffix.lower() not in formats or not (path.is_file() or path.suffix.lower() == ".mff"):
                continue
            parts = path.relative_to(project.bids).parts
            session = parts[1] if parts[1].startswith("ses-") else ""
            data = eeg_data_file(path)
            back[str(data)] = path
            items.append((data, parts[0], session, "eeg"))
    return items, {str(eeg_data_file(path)) for path in read}, back


def _mri_items(project, modality: str, rows) -> tuple[list, set[str], dict]:
    """(items, read files, {(subject, session): main files}) over every visit of the inventory."""
    items, read, main = [], set(), {}
    kind = MAIN_KIND[modality]
    for row in rows:
        subject, session = row.participant_id, row.session_id
        visit = _visit_folder(project, subject, session)
        files = main_files(project, modality, subject, session)
        t1w = _nifti_files(visit / "anat", "*_T1w.nii*")
        items += [(path, subject, session, kind) for path in files] + [(path, subject, session, "T1w") for path in t1w]
        if not files or not t1w:   # the MRI routes process only visits with their data and a T1w
            continue
        main[(subject, session)] = files
        if modality == "flair":
            from .flair_inputs import choose
            read |= {str(path) for path in (choose(visit / "anat", "FLAIR")[0], choose(visit / "anat", "T1w")[0])
                     if path is not None}
        else:
            read |= {str(path) for path in files + t1w}
    return items, read, main


def route_check(project, modality: str, rows, repo: Path | None = None, *, write: bool = True) -> DuplicateCheck:
    """The dataset-wide duplicate check of one route over every visit of the inventory (rows). write=False reads
    and computes only (the digest cache is read, neither it nor the table is written)."""
    result = DuplicateCheck()
    if modality not in ROUTES:
        return result
    if not getattr(project, "duplicate_check", True):
        if write:
            write_table(table_path(project, modality), [])
        return result
    kind = MAIN_KIND[modality]
    decisions = read_decisions(decisions_path(project))
    cache = DigestCache(Path(project.output) / modality / CACHE, read_only=not write)
    if modality == "eeg":
        items, read, back = _eeg_items(project, repo)
        by_name = {Path(recording).name: Path(data).name for data, recording in back.items()}
        decisions.update({by_name[name]: value for name, value in list(decisions.items()) if name in by_name})
        main = {}
        for path, subject, session, _ in items:
            if str(path) in read:
                main.setdefault((subject, session), []).append(path)
        meta = None
    else:
        items, read, main = _mri_items(project, modality, rows)
        back = {}
        bids = project.bids
        meta = lambda path: inherited_metadata(Path(path), bids)[0]  # noqa: E731
    hits = dataset_duplicates(items, {kind}, decisions, meta, cache)
    whole = session_actions(hits, items, {kind})
    visits_out = dict(whole)
    # Files the route never reads: a copy there changes nothing (recorded, no stop).
    for hit in hits:
        if hit["path"] in read or hit["action"] not in ("exclude", "decide"):
            continue
        if hit["action"] == "decide":
            hit.update(level="INFO", code="duplicate_not_read", action="note",
                       detail=hit["detail"].split(": which subject", 1)[0].split(": whose anatomy", 1)[0]
                       + ": in a file this route does not read; recorded only, no stop (a person decides before "
                         "a route reads it)")
        elif hit["code"] != "duplicate_session":
            hit.update(action="note", detail=hit["detail"] + "; this route does not read the file (no effect)")
    if modality == "flair":   # one FLAIR per visit is read: two identical candidates change nothing
        for hit in hits:
            if hit["code"] == "duplicate_run" and hit["kind"] == kind and hit["action"] == "exclude" and \
                    "a person's decision" not in hit["detail"]:
                hit.update(action="note", detail=hit["detail"].split(":")[0] + ": identical images of one visit; "
                           "the visit reads only one of them (no effect)")
    dropped: dict[tuple[str, str], set[str]] = {}
    for hit in hits:
        key = (hit["sub"], hit["ses"])
        if hit["action"] != "exclude" or key in visits_out:
            continue
        if hit["kind"] == "T1w":   # a T1w a person excluded: the tools would still read it, so the visit goes
            if hit["path"] in read:
                visits_out[key] = f"its T1w {Path(hit['path']).name} is excluded ({hit['detail']})"
            continue
        dropped.setdefault(key, set()).add(hit["path"])
    for key, paths in dropped.items():
        files_read = [str(path) for path in main.get(key, []) if str(path) in read]
        # FLAIR reads one FLAIR per visit (the chosen one); the other routes read every main file of the visit
        if files_read and (any if modality == "flair" else all)(path in paths for path in files_read):
            visits_out[key] = "every file of the visit this route reads is a left-out copy"
    if modality in ("fmri", "dwi"):
        _filters(modality, hits, main, dropped, visits_out)
    accepted = set(getattr(project, "accept_preflight", ()) or ())
    for hit in hits:
        if hit["level"] == "ERROR" and hit["code"] in accepted:
            hit.update(level="WARN", action="accepted", detail=hit["detail"] + "; accepted by "
                       "[execution].accept_preflight (both copies are processed)")
    for hit in hits:
        key = (hit["sub"], hit["ses"])
        out = key in visits_out and hit["action"] == "exclude"
        if key in visits_out and hit["action"] == "exclude" and "left out" not in hit["detail"]:
            hit["detail"] += f"; the visit is left out ({visits_out[key]})"
        shown = back.get(hit["path"], hit["path"])
        kept = back.get(hit["keep"], hit["keep"]) if hit["keep"] else ""
        result.rows.append({"action": hit["action"], "level": hit["level"], "code": hit["code"],
                            "participant_id": hit["sub"], "session_id": hit["ses"], "kind": hit["kind"],
                            "file": str(shown), "kept_file": str(kept), "visit_out": "1" if out else "",
                            "detail": hit["detail"]})
        result.findings.append(Finding(hit["level"], hit["code"], str(shown),
                                       hit["detail"] + (f" [keep {Path(kept).name}]" if kept else ""),
                                       hit["sub"], hit["ses"]))
    result.visits_out = {key: f"duplicate scan: {reason}" for key, reason in visits_out.items()}
    if write:
        write_table(table_path(project, modality), result.rows)
    return result


def _filters(modality: str, hits: list[dict], main: dict, dropped: dict, visits_out: dict) -> None:
    """fMRI: per visit, DWI: per subject (QSIPrep runs a subject's visits together): copies a run filter cannot leave
    out become ERROR duplicate_run_unfilterable."""
    groups: dict = {}
    for key, paths in dropped.items():
        if key in visits_out or key not in main:
            continue
        group = key if modality == "fmri" else key[0]
        groups.setdefault(group, set()).update(paths)
    for group, paths in groups.items():
        visits = [key for key in main if (key if modality == "fmri" else key[0]) == group and key not in visits_out]
        names = [path.name for key in visits for path in main[key]]
        runs, why = run_filter(names, {Path(path).name for path in paths})
        if runs is not None:
            continue
        for hit in hits:
            if hit["path"] in paths and hit["action"] == "exclude":
                hit.update(level="ERROR", code="duplicate_run_unfilterable", action="decide",
                           detail=hit["detail"] + f"; no BIDS filter can leave it out ({why}): make a working copy "
                                  "of the BIDS input without the copy (raw data stay read only) and point "
                                  "[project].bids at it, or decide keep in the duplicate decisions table")


def write_table(path: Path, rows: list[dict]) -> Path:
    from .locks import temporary_path
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = temporary_path(path)
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=TABLE_FIELDS, delimiter="\t", lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)
    return path


def read_table(project, modality: str) -> list[dict]:
    path = table_path(project, modality)
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


# ---------------------------------------------------------------- what the runs and tables read


def left_out_visits(project, modality: str) -> dict[tuple[str, str], str]:
    """(participant_id, session_id) -> reason of the visits the latest plan left out as copies."""
    result: dict[tuple[str, str], str] = {}
    for row in read_table(project, modality):
        if row.get("visit_out") == "1":
            key = (row.get("participant_id", ""), row.get("session_id", ""))
            reason = f"duplicate scan: {Path(row.get('file', '')).name} {row.get('detail', '')}".strip()
            result[key] = result.get(key) or reason
    return result


def excluded_files(project, modality: str, subject: str | None = None, session: str | None = None) -> set[str]:
    """File names of main files the latest plan left out as copies (of one visit, or of every visit)."""
    kind = MAIN_KIND.get(modality)
    return {Path(row.get("file", "")).name for row in read_table(project, modality)
            if row.get("action") == "exclude" and row.get("kind") == kind
            and (subject is None or row.get("participant_id") == subject)
            and (session is None or row.get("session_id") == session)}


def fmri_filter(project, subject: str, session: str) -> list[str] | None:
    """Kept BOLD run numbers of one visit when copies are left out (the BIDS filter "bold": {"run": [...]}), None
    when nothing is left out. ValueError when no filter can leave the copies out (the plan stops on that)."""
    copies = excluded_files(project, "fmri", subject, session)
    if not copies:
        return None
    names = [path.name for path in main_files(project, "fmri", subject, session)]
    if not copies & set(names):
        return None
    runs, why = run_filter(names, copies & set(names))
    if runs is None:
        raise ValueError(f"duplicate copies {sorted(copies)} of {subject} {session} cannot be left out by a BIDS "
                         f"filter ({why}); see {table_path(project, 'fmri')}")
    return runs


def sbref_runs_ok(project, subject: str, session: str) -> bool:
    """The run filter may also select sbref images only when every sbref of the visit has a run entity (else it would
    leave every sbref out)."""
    folder = _visit_folder(project, subject, session) / "func"
    sbrefs = _nifti_files(folder, "*_sbref.nii*")
    return bool(sbrefs) and all(_RUN.search(path.name) for path in sbrefs)


def dwi_filter(project, subject: str, sessions) -> dict | None:
    """QSIPrep --bids-filter-file content {"dwi": {"run": [kept runs as strings]}} for one subject when DWI copies are
    left out, else None (QSIPrep would concatenate a copy into the visit's data)."""
    copies = excluded_files(project, "dwi", subject)
    if not copies:
        return None
    names = [path.name for session in sessions for path in main_files(project, "dwi", subject, session)]
    if not copies & set(names):
        return None
    runs, why = run_filter(names, copies & set(names))
    if runs is None:
        raise ValueError(f"duplicate DWI copies {sorted(copies)} of {subject} cannot be left out by a BIDS filter "
                         f"({why}); see {table_path(project, 'dwi')}")
    return {"dwi": {"run": runs}}


def _copy_prefixes(project, modality: str, subject: str, session: str) -> list[str]:
    """Name prefixes of the derivatives of left-out copies (sub-X_ses-Y_task-rest_run-2_ for a BOLD copy)."""
    out = []
    for name in excluded_files(project, modality, subject, session):
        stem = re.sub(r"\.nii(\.gz)?$", "", name)
        out.append(stem.rsplit("_", 1)[0] + "_")
    return out


def set_aside_outputs(project, output: Path, subject: str, session: str) -> list[Path]:
    """Move outputs an earlier run made from left-out fMRI copies (derivatives, connectivity, automatic QC of the
    visit) to <output>/duplicates_set_aside/, so no table, QC summary or package counts them (PL 199 in docs/LESSONS.md). Returns the
    moved files (their new place)."""
    prefixes = _copy_prefixes(project, "fmri", subject, session)
    if not prefixes:
        return []
    tag = f"{subject}_{session}" if session else subject
    folders = [output / "derivatives" / subject / session if session else output / "derivatives" / subject,
               output / "connectivity" / subject / session if session else output / "connectivity" / subject,
               output / "qc" / "auto" / tag]
    moved = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.name.startswith(tuple(prefixes)):
                target = output / SET_ASIDE / path.relative_to(output)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(target))
                moved.append(target)
    return moved


def is_copy_output(name: str, prefixes) -> bool:
    return bool(prefixes) and name.startswith(tuple(prefixes))


def fmri_copy_prefixes(project) -> list[str]:
    """Name prefixes of every left-out fMRI copy (for tables built over the whole route)."""
    return [re.sub(r"\.nii(\.gz)?$", "", name).rsplit("_", 1)[0] + "_" for name in excluded_files(project, "fmri")]


# ---------------------------------------------------------------- reporting


def counts(rows: list[dict]) -> dict[str, int]:
    result = {"exclude": 0, "decide": 0, "note": 0, "keep": 0, "accepted": 0}
    for row in rows:
        result[row.get("action", "")] = result.get(row.get("action", ""), 0) + 1
    result["visits_out"] = len({(row.get("participant_id"), row.get("session_id")) for row in rows
                                if row.get("visit_out") == "1"})
    return result


def summary(project, modality: str, rows: list[dict] | None = None) -> str | None:
    """One line with the counts of a route's duplicate check (rows, default the latest plan's table), None without
    hits."""
    rows = read_table(project, modality) if rows is None else rows
    if not rows:
        return None
    n = counts(rows)
    return (f"duplicate scans: {n['exclude']} copies left out ({n['visits_out']} whole visits), {n['decide']} need a "
            f"person's decision ({decisions_path(project)}), {n['note'] + n['keep'] + n['accepted']} notes; "
            f"every hit: {table_path(project, modality)}")


def report_lines(project, modalities) -> list[str]:
    """Every hit of the latest plan (action, code, file, kept file) and the counts, per route."""
    lines = []
    for modality in modalities:
        rows = read_table(project, modality)
        if not rows:
            continue
        lines.append(f"{modality}: {summary(project, modality, rows)}")
        for row in rows:
            kept = f" [keep {Path(row['kept_file']).name}]" if row.get("kept_file") else ""
            lines.append(f"  {row['action']:8} {row['level']:5} {row['code']:26} {Path(row['file']).name}{kept}")
    return lines
