#!/usr/bin/env python3
"""Find scans stored twice: runs of one session (duplicate_findings) and copies over the whole dataset
(dataset_duplicates, route_rules; used by check_dwi_inputs.py; standard library only).

Archives can list one acquisition twice: a second upload under a new image ID, one image converted twice, or a "split"
series that is a copy of the original. When sessions are built from the archive both copies become two runs of the same
session (run-01 / run-02), and the pipeline then delivers the scan twice: connectivity, tables and QC count it twice and
the two runs look perfectly reproducible.

duplicate_findings(images, meta) -> [(level, code, path, detail), ...] for the images of ONE session and one modality:
  ERROR duplicate_run      the voxel data equal those of an earlier run of the session (header dimensions, data type
                           and voxel size, then every voxel byte). The earlier run (sorted file name, i.e. the lower run
                           number) is the one to keep; leave this one out (move it out of the working BIDS view, record
                           it as an excluded run) and repoint field maps whose IntendedFor names it, then run again.
                           Stop the run on it: do not leave the session out, its kept run must be processed.
  WARN  same_acquisition   same SeriesNumber AND same AcquisitionTime in the sidecars as an earlier run, but the data
                           differ (e.g. a split or partial conversion of different length): look at both before deciding.
                           Echoes and parts (magnitude / phase) of one run share these values and are not compared.
Cost: the header + the first 4 MB of voxel data of every image that shares its dimensions with another image of the
session; the whole image only when those first bytes are equal (i.e. almost only for real duplicates).

usage: duplicate_runs.py <image> <image> [...]   (images of one session; prints the ERROR rows)
The dataset-wide functions are described below dataset_duplicates.
"""
import gzip
import hashlib
import re
import struct
import zlib
from pathlib import Path

PREFIX = 4 << 20
RUN_PART = re.compile(r"_(?:echo|part)-[A-Za-z0-9]+")


def _open(p):
    return gzip.open(p, "rb") if str(p).endswith(".gz") else open(p, "rb")


def header_key(p):
    """(dim[0:8], datatype, pixdim[1:5], vox_offset) or None when the header cannot be read."""
    try:
        with _open(p) as fh:
            h = fh.read(352)
    except (OSError, EOFError, zlib.error):
        return None
    if len(h) < 348:
        return None
    e = "<" if struct.unpack("<I", h[:4])[0] == 348 else ">"
    dim = struct.unpack(e + "8h", h[40:56])
    datatype = struct.unpack(e + "h", h[70:72])[0]
    pix = tuple(round(x, 4) for x in struct.unpack(e + "8f", h[76:108])[1:5])
    try:
        vox = int(struct.unpack(e + "f", h[108:112])[0]) or 352
    except (ValueError, OverflowError):      # NaN or infinite vox_offset
        vox = 352
    return dim, datatype, pix, vox


def voxel_digest(p, vox_offset, limit=None):
    """SHA-1 of the voxel bytes (from vox_offset; the first `limit` bytes, or all), None on a read error."""
    h = hashlib.sha1()
    try:
        with _open(p) as fh:
            fh.read(vox_offset)
            left = limit
            while left is None or left > 0:
                chunk = fh.read(1 << 22 if left is None else min(1 << 22, left))
                if not chunk:
                    break
                h.update(chunk)
                if left is not None:
                    left -= len(chunk)
    except (OSError, EOFError, zlib.error):
        return None
    return h.hexdigest()


def duplicate_findings(images, meta=None):
    """images: Paths of one session and modality; meta: function Path -> merged sidecar dict (optional)."""
    images = sorted(Path(p) for p in images)
    out, dup_of = [], {}
    keys = {p: header_key(p) for p in images}
    groups = {}
    for p in images:
        if keys[p] is not None:
            groups.setdefault(keys[p][:3], []).append(p)
    for grp in groups.values():
        if len(grp) < 2:
            continue
        pre = {p: voxel_digest(p, keys[p][3], PREFIX) for p in grp}
        full = {}
        for i, p in enumerate(grp):
            for q in grp[:i]:
                if q in dup_of or pre[p] is None or pre[p] != pre[q]:
                    continue
                for x in (p, q):
                    if x not in full:
                        full[x] = voxel_digest(x, keys[x][3])
                if full[p] is not None and full[p] == full[q]:
                    dup_of[p] = q
                    break
    for p, q in sorted(dup_of.items()):
        out.append(("ERROR", "duplicate_run", p, f"same voxel data as {q.name}: keep {q.name}, leave this run out "
                    f"(move it out of the working BIDS view, record it as an excluded run, repoint field maps that "
                    f"name it), then run again"))
    if meta is not None:
        seen = {}
        for p in images:
            m = meta(p) or {}
            sn, at = m.get("SeriesNumber"), m.get("AcquisitionTime")
            if sn is None or at in (None, "", "None"):
                continue
            k = (str(sn), str(at))
            if k in seen and p not in dup_of and RUN_PART.sub("", seen[k].name) != RUN_PART.sub("", p.name):
                out.append(("WARN", "same_acquisition", p, f"SeriesNumber {sn} and AcquisitionTime {at} as "
                            f"{seen[k].name}, but different data: a split or partial copy? look at both"))
            seen.setdefault(k, p)
    return out


# ---------------------------------------------------------------- the whole dataset (every pre-flight)
# dataset_duplicates(items, main_kinds, decisions, meta, cache) -> [hit dict]: the same scan within a visit, in two
# sessions of a subject, or under two subjects (one subject's only session can be a byte copy of another subject's
# scan). items = [(path, subject, session, kind)], kind "T1w" or the route's main kind ("bold", "dwi", "FLAIR", "eeg").
# NIfTI by voxel data (header key, then the first 4 MB after the leading zero bytes, every byte only for candidates),
# other files (EEG raw data) by bytes; files without any non-zero byte are not compared. Hit keys: level, code, path,
# kind, sub, ses, keep, action (exclude / decide / note / keep), detail.
#   main file, same visit           duplicate_run            WARN exclude: keep the earlier run (natural name order)
#   main file, other session        duplicate_scan_session   WARN exclude: keep the earlier session's scan
#   T1w, same visit                 duplicate_t1w_run        WARN note (identical T1w runs average to the same image)
#   T1w, other session              duplicate_t1w_session    ERROR decide: whose anatomy is it?
#   any file under another subject  duplicate_scan_subject   ERROR decide: which subject owns it? never guessed
#   every main file and T1w of a visit copies of another session: duplicate_session (session_actions)
# route_rules() then applies what a route reads: copies in files it never reads are notes (duplicate_not_read), a
# visit whose every read main file is a copy is left out, copies no run filter can leave out become ERROR
# duplicate_run_unfilterable. A person's decisions: read_decisions(<decisions.tsv>) (file, decision exclude / keep,
# reason, decided_by, date); a cross-subject group is resolved when at most one copy is undecided.
import csv  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

NAT = re.compile(r"(\d+)")
RUN = re.compile(r"_run-([0-9]+)(?=_)")
STOP_CODES = ("duplicate_scan_subject", "duplicate_t1w_session", "duplicate_run_unfilterable")


def natural(s):
    return [int(t) if t.isdigit() else t for t in NAT.split(str(s))]


def is_nifti(p):
    return str(p).endswith((".nii", ".nii.gz"))


def scan_key(p):
    """(comparison key, data offset), or (None, 0) when the file cannot be read."""
    if is_nifti(p):
        k = header_key(p)
        return (("nii",) + tuple(k[:3]), k[3]) if k else (None, 0)
    try:
        return ("file", "".join(Path(p).suffixes[-2:]).lower(), os.path.getsize(p)), 0
    except OSError:
        return None, 0


def content_digest(p, offset, limit=None):
    """SHA-1 of the data from `offset`: every byte (limit None), or `limit` bytes after the leading zero bytes (their
    count is part of the digest). None on a read error and for data without any non-zero byte."""
    h = hashlib.sha1()
    try:
        with (_open(p) if is_nifti(p) else open(p, "rb")) as fh:
            fh.read(offset)
            if limit is not None:
                zeros = 0
                while True:
                    chunk = fh.read(1 << 20)
                    if not chunk or chunk.strip(b"\0"):
                        break
                    zeros += len(chunk)
                if not chunk:
                    return None
                h.update(str(zeros).encode())
                left = limit
                while chunk and left > 0:
                    h.update(chunk[:left])
                    left -= len(chunk[:left])
                    chunk = fh.read(min(1 << 22, left)) if left > 0 else b""
            else:
                while True:
                    chunk = fh.read(1 << 22)
                    if not chunk:
                        break
                    h.update(chunk)
    except (OSError, EOFError, zlib.error):
        return None
    return h.hexdigest()


def _tup(v):
    return tuple(_tup(x) for x in v) if isinstance(v, list) else v


class DigestCache:
    """Key / prefix / full digests per file, reused while size and mtime stay the same (JSON lines)."""

    def __init__(self, path=None):
        self.path, self.d, self.dirty = (str(path) if path else None), {}, False
        if self.path and os.path.isfile(self.path):
            try:
                with open(self.path) as fh:
                    for line in fh:
                        r = json.loads(line)
                        self.d[r["p"]] = r
            except (OSError, ValueError, KeyError, TypeError):
                self.d = {}

    def get(self, p, what, fn):
        p = str(p)
        try:
            st = os.stat(p)
        except OSError:
            return fn()
        sig = [st.st_size, st.st_mtime_ns]
        r = self.d.get(p)
        if not r or r.get("sig") != sig:
            r = self.d[p] = {"p": p, "sig": sig}
        if what not in r:
            v = fn()
            r[what] = list(v) if isinstance(v, tuple) else v
            self.dirty = True
        return _tup(r[what])

    def save(self):
        if not (self.path and self.dirty):
            return
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            with open(tmp, "w") as fh:
                for r in self.d.values():
                    fh.write(json.dumps(r) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            pass


def read_decisions(path):
    """{file name: "exclude" | "keep"} of a decisions table; {} without the file."""
    out = {}
    if not path or not os.path.isfile(str(path)):
        return out
    with open(str(path), newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            f, d = os.path.basename(str(r.get("file") or "").strip()), str(r.get("decision") or "").strip().lower()
            if f and d in ("exclude", "keep"):
                out[f] = d
    return out


def _clusters(items, cache):
    key = {}
    for i, it in enumerate(items):
        k, off = cache.get(it[0], "key", lambda p=it[0]: scan_key(p))
        if k is not None:
            key[i] = (k, off)
    by = {}
    for i, (k, _) in key.items():
        by.setdefault(k, []).append(i)
    out = []
    for grp in by.values():
        if len(grp) < 2:
            continue
        real = {}
        for i in grp:   # the same file linked twice: identical without reading it
            real.setdefault(os.path.realpath(str(items[i][0])), []).append(i)
        reps = [v[0] for v in real.values()]
        pre = {}
        for i in reps if len(reps) > 1 else []:
            d = cache.get(items[i][0], "prefix", lambda i=i: content_digest(items[i][0], key[i][1], PREFIX))
            if d is not None:
                pre.setdefault(d, []).append(i)
        full = {}
        for same in pre.values():
            for i in same if len(same) > 1 else []:
                d = cache.get(items[i][0], "full", lambda i=i: content_digest(items[i][0], key[i][1]))
                if d is not None:
                    full.setdefault(d, []).append(i)
        merged = [v for v in real.values() if len(v) > 1]
        for v in full.values():
            if len(v) > 1:
                merged.append(sorted(j for i in v for j in real[os.path.realpath(str(items[i][0]))]))
        for v in merged:
            v = set(v)
            for c in [c for c in out if c & v]:
                v |= c
                out.remove(c)
            out.append(v)
    return [sorted(c, key=lambda i: (natural(items[i][1]), natural(items[i][2]), natural(Path(items[i][0]).name)))
            for c in out]


def _hit(items, i, level, code, keep, action, detail):
    p, s, e, k = items[i]
    return {"level": level, "code": code, "path": str(p), "kind": k, "sub": s, "ses": e,
            "keep": str(items[keep][0]) if keep is not None else "", "action": action, "detail": detail}


def dataset_duplicates(items, main_kinds, decisions=None, meta=None, cache=None):
    decisions = decisions or {}
    cache = cache if isinstance(cache, DigestCache) else DigestCache(cache)
    items = [(Path(p), str(s), str(e), str(k)) for p, s, e, k in items]
    out = []
    for c in _clusters(items, cache):
        names = ", ".join(items[i][0].name for i in c)
        dec = {i: decisions.get(items[i][0].name) for i in c}
        if len({items[i][1] for i in c}) > 1:
            und = [i for i in c if dec[i] is None]
            for i in c:
                if dec[i] == "exclude":
                    out.append(_hit(items, i, "WARN", "duplicate_scan_subject", None, "exclude",
                                    "same data under several subjects (%s): excluded by a person's decision" % names))
                elif dec[i] == "keep" or len(und) <= 1:
                    out.append(_hit(items, i, "INFO", "duplicate_scan_subject", None, "keep",
                                    "same data under several subjects (%s): kept (%s)" % (
                                        names, "a person's decision" if dec[i] == "keep"
                                        else "the other copies are decided")))
                else:
                    out.append(_hit(items, i, "ERROR", "duplicate_scan_subject", None, "decide",
                                    "same data under several subjects (%s): which subject owns the scan? A person "
                                    "decides (sidecar times, scanner, the subjects' other visits) and records it in "
                                    "the duplicate decisions table; never guessed" % names))
            continue
        cand = [i for i in c if dec[i] != "exclude"]
        keep = cand[0] if cand else c[0]
        for i in c:
            if i == keep:
                continue
            same = items[i][2] == items[keep][2]
            code = "duplicate_run" if same else "duplicate_scan_session"
            kept = items[keep][0].name
            if dec[i] == "exclude":
                out.append(_hit(items, i, "WARN", code, keep, "exclude",
                                "same data as %s: excluded by a person's decision" % kept))
            elif dec[i] == "keep":
                out.append(_hit(items, i, "INFO", code, keep, "keep", "same data as %s: kept by a person's decision"
                                % kept))
            elif items[i][3] in main_kinds:
                out.append(_hit(items, i, "WARN", code, keep, "exclude",
                                "same data as %s: keep the earlier %s's scan, this copy is left out"
                                % (kept, "run" if same else "session")))
            elif same:
                out.append(_hit(items, i, "WARN", "duplicate_t1w_run", keep, "note",
                                "same data as %s of the visit: identical T1w runs average to the same image "
                                "(no effect)" % kept))
            else:
                out.append(_hit(items, i, "ERROR", "duplicate_t1w_session", keep, "decide",
                                "same data as %s (%s) while the %s data of this visit differ: whose anatomy is it? A "
                                "person decides (exclude the visit, or keep it) in the duplicate decisions table"
                                % (kept, items[keep][2] or "no session", "/".join(sorted(main_kinds)))))
    if meta is not None:   # same SeriesNumber + AcquisitionTime, different data (per visit, main files)
        flagged = {r["path"] for r in out}
        seen = {}
        for p, s, e, k in sorted(items, key=lambda x: natural(x[0].name)):
            if k not in main_kinds or str(p) in flagged:
                continue
            m = meta(p) or {}
            sn, at = m.get("SeriesNumber"), m.get("AcquisitionTime")
            if sn is None or at in (None, "", "None"):
                continue
            q = seen.setdefault((s, e, k, str(sn), str(at)), p)
            if q != p and RUN_PART.sub("", q.name) != RUN_PART.sub("", p.name):
                out.append({"level": "WARN", "code": "same_acquisition", "path": str(p), "kind": k, "sub": s,
                            "ses": e, "keep": "", "action": "note", "detail": "SeriesNumber %s and AcquisitionTime %s "
                            "as %s, but different data: a split or partial copy? look at both" % (sn, at, q.name)})
    cache.save()
    return out


def session_actions(findings, items, main_kinds):
    """{(sub, ses): detail} of visits to leave out whole (every main file and T1w a copy of another session of the
    subject); their rows change in place to code duplicate_session."""
    per, ses_of = {}, {}
    for p, s, e, k in items:
        per.setdefault((str(s), str(e)), []).append((str(p), str(k)))
        ses_of[str(p)] = str(e)
    dup = {r["path"]: r for r in findings if r["code"] in ("duplicate_scan_session", "duplicate_t1w_session")
           and r["action"] in ("exclude", "decide")}
    out = {}
    for key, imgs in per.items():
        if any(k in main_kinds for _, k in imgs) and all(p in dup for p, _ in imgs):
            others = sorted({ses_of.get(dup[p]["keep"], "?") or "?" for p, _ in imgs}, key=natural)
            out[key] = "every scan of the visit is a copy of %s of the same subject" % ", ".join(others)
    for r in findings:
        if (r["sub"], r["ses"]) not in out:
            continue
        if r["code"] == "duplicate_t1w_session":
            r.update(level="WARN", code="duplicate_session", action="exclude",
                     detail=r["detail"].split(" while ")[0] + ": the whole visit is a copy, it is left out")
        elif r["code"] == "duplicate_scan_session":
            r["code"] = "duplicate_session"
    return out


def run_filter(names, dropped):
    """(sorted kept run numbers as strings, "") or (None, reason) for a BIDS filter on the run entity."""
    dropped = set(dropped)
    if not dropped:
        return None, "nothing to leave out"
    runs = {n: RUN.search(n) for n in names}
    if not all(runs.values()):
        return None, "a file without run entity: " + ", ".join(n for n in names if not runs[n])
    drop = {int(runs[n].group(1)) for n in names if n in dropped}
    keep = {int(runs[n].group(1)) for n in names if n not in dropped}
    both = sorted(drop & keep)
    if both:
        return None, "run number(s) %s are used by a copy and by a kept file" % both
    return [str(x) for x in sorted(keep)], ""


def route_rules(hits, items, main_kind, read, main, filter_unit=None):
    """What a route makes of the hits (changed in place); returns {(sub, ses): reason} of the visits left out.
    read: paths (str) the route reads; main: {(sub, ses): [main files]}; filter_unit: "visit" (fMRI: one BIDS filter
    per visit) or "subject" (DWI: QSIPrep runs a subject's visits together) to check the run filter, None: no filter."""
    out = session_actions(hits, items, {main_kind})
    for h in hits:
        if h["path"] in read or h["action"] not in ("exclude", "decide"):
            continue
        if h["action"] == "decide":
            h.update(level="INFO", code="duplicate_not_read", action="note",
                     detail=h["detail"].split(": which subject", 1)[0].split(": whose anatomy", 1)[0]
                     + ": in a file this route does not read; recorded only, no stop")
        elif h["code"] != "duplicate_session":
            h.update(action="note", detail=h["detail"] + "; this route does not read the file (no effect)")
    dropped = {}
    for h in hits:
        key = (h["sub"], h["ses"])
        if h["action"] != "exclude" or key in out:
            continue
        if h["kind"] == "T1w":
            if h["path"] in read:
                out[key] = "its T1w %s is excluded (%s)" % (Path(h["path"]).name, h["detail"])
            continue
        dropped.setdefault(key, set()).add(h["path"])
    for key, paths in dropped.items():
        files = [str(p) for p in main.get(key, []) if str(p) in read]
        if files and all(p in paths for p in files):
            out[key] = "every file of the visit this route reads is a left-out copy"
    if filter_unit:
        groups = {}
        for key, paths in dropped.items():
            if key not in out and key in main:
                groups.setdefault(key if filter_unit == "visit" else key[0], set()).update(paths)
        for g, paths in groups.items():
            visits = [k for k in main if (k if filter_unit == "visit" else k[0]) == g and k not in out]
            runs, why = run_filter([p.name for k in visits for p in main[k]], {Path(p).name for p in paths})
            if runs is None:
                for h in hits:
                    if h["path"] in paths and h["action"] == "exclude":
                        h.update(level="ERROR", code="duplicate_run_unfilterable", action="decide",
                                 detail=h["detail"] + "; no BIDS filter can leave it out (%s): make a working copy of "
                                 "the BIDS input without the copy, or decide keep" % why)
    for h in hits:
        if (h["sub"], h["ses"]) in out and h["action"] == "exclude" and "left out" not in h["detail"]:
            h["detail"] += "; the visit is left out (%s)" % out[(h["sub"], h["ses"])]
    return out


ACTION_COLS = ("action", "level", "code", "sub", "ses", "kind", "path", "keep", "visit_out", "detail")


def write_actions(path, hits, visits_out):
    """Every hit as a TSV (columns ACTION_COLS); visit_out 1 = the visit is left out whole."""
    with open(str(path), "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(ACTION_COLS)
        for h in hits:
            out = "1" if (h["sub"], h["ses"]) in visits_out and h["action"] == "exclude" else ""
            w.writerow([h["action"], h["level"], h["code"], h["sub"], h["ses"], h["kind"], h["path"], h["keep"], out,
                        h["detail"]])


if __name__ == "__main__":
    import sys
    for r in duplicate_findings(sys.argv[1:]):
        print(*r, sep="\t")
