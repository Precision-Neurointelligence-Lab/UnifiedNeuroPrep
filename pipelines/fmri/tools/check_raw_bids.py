#!/usr/bin/env python3
"""Pre-flight check of a raw BIDS tree BEFORE submitting fMRIPrep (any dataset). Every check below caught a real
failure or a silent inconsistency in lab data; fix or decide on each finding first, because fMRIPrep reads inputs and
metadata when a job starts and changing them under running jobs breaks those jobs.

usage: check_raw_bids.py <bids_dir> [--report runs.tsv] [--gzip-test] [--sessions sub-X_ses-Y ...]

Per BOLD run (JSON sidecars merged with BIDS inheritance: dataset > subject > session > run level):
  ERROR  no_tr                RepetitionTime missing in every sidecar (fMRIPrep then trusts the NIfTI header)
  ERROR  tr_invalid           RepetitionTime is not a number
  WARN   header_tr_differs    NIfTI pixdim[4] != JSON TR: fMRIPrep uses the JSON TR but its output NIfTI keeps the raw
                              pixdim[4]; ROI step 2 of this pipeline reads the sidecar TR, so only older header-based outputs are affected
  WARN   no_slicetiming       no SliceTiming: fMRIPrep silently skips slice-timing correction for this run
  ERROR  slicetiming_length   len(SliceTiming) != number of slices: 3dTshift fails (late, after hours of work)
  ERROR  slicetiming_range    a SliceTiming value is < 0 or >= TR
  ERROR  slicetiming_invalid  SliceTiming is not a list of numbers (e.g. strings or null inside)
  ERROR  run_too_short        fewer than 34 volumes: the 0.01-0.1 Hz band-pass (filtfilt, padlen 33) cannot run
  ERROR  too_few_slices       fewer than 10 slices: not a whole-brain BOLD (e.g. an incomplete DICOM conversion with
                              1 slice; fMRIPrep's head-motion step then fails, 2026-11-19 ExampleStudy): leave the run out
                              (excluded_runs.tsv) or convert it again
  WARN   near_min_volumes     34-39 volumes: after fMRIPrep drops the non-steady volumes (usually 1-4) fewer than 34
                              may remain and the band-pass cannot run (2026-11-24 ExampleStudy: 34 volumes -> 33); the run is
                              then left out at step 2 (excluded_runs.tsv), the session's other runs are processed
  WARN   short_run            fewer than 100 volumes (aborted scan?)
Per task label (resting state or task? tools/task_types.py; decisions in --task-types, run_all.sh passes
$DATA_ROOT/task_types.tsv): one row per label, path = an example run
  ERROR  task_type_unclear    the label could not be classified (e.g. restfilm, rs, bold, a rest label with a task
                              TaskName): ASK the person responsible, write rest / task / exclude and source=person into
                              task_types.tsv, run again
  WARN   task_bold            task fMRI (e.g. task-nback): left out of the resting-state pipeline by the BIDS filter,
                              kept for a task pipeline (task_ prefix, tools/box_layout.py)
  INFO   task_excluded        a person decided exclude: the label is not processed
  ERROR  gzip                 (--gzip-test) the file does not decompress completely (truncated at the source)
  ERROR  unreadable_header    NIfTI header cannot be read (empty file, truncated before 348 bytes, broken gzip)
  ERROR  no_orientation       (T1w, T2w, FLAIR, BOLD) qform_code = sform_code = 0: the header does not say how the
                              voxel axes lie in the head. fMRIPrep and FreeSurfer then assume one, and the anatomy is
                              silently turned (often 90 degrees) or mirrored left-right; FreeSurfer stops at the Talairach
                              check for part of such images and runs on the wrong orientation for the rest (ExampleStudy
                              Vision 1.5 T, 2026-11-03). Determine the orientation (in-plane from the image, left-right
                              only against an image of the same subject with a valid header), write header-fixed copies
                              (voxel data unchanged), or leave the images out. Never guess left-right
Per session (field maps; fMRIPrep uses a field map only when IntendedFor names the BOLD file or the BOLD's
B0FieldSource (inheritance included) equals the field map's B0FieldIdentifier; otherwise it silently skips SDC):
  WARN   intendedfor_missing_target  an IntendedFor entry names a file that is not there (harmless when that run was
                                     deliberately not downloaded; a problem when a ses-01 view renamed the BOLD files)
  ERROR  fmap_not_linked             the session has field maps for functional data but none is linked to this BOLD
                                     run: no SDC (SUDMEX-CONN 2026-11-01: the ses-01 view broke every IntendedFor)
  WARN   fmap_for_other_modality     the session's field maps all name another modality (dwi): no SDC for BOLD, as
                                     intended by the release (SUDMEX-CONN sub-015, sub-022)
  WARN   fmap_json_unlinked          a field-map JSON has neither IntendedFor nor B0FieldIdentifier
Per session:
  ERROR  no_t1w               BOLD but no T1w: fMRIPrep cannot run the session
  WARN   multiple_t1w         more than one T1w: choose one explicitly (lab rule: the T1w named by a JSON sidecar first, else the one judged best from the image, else the lowest run number)
  WARN   t2w_would_be_used    T2w with voxels < 1.2 mm: recon-all -T2pial and T2w BOLD init unless --ignore t2w
  WARN   flair_would_be_used  FLAIR < 1.2 mm and no usable T2w: recon-all -FLAIRpial unless --ignore flair
  INFO   t2w_flair_present    present but too coarse to be used (no effect)
  WARN   non_bids_file        file in anat/func that BIDS does not name (ignored by fMRIPrep; check what it is)
Any level (dataset, subject, session, anat/func/fmap):
  ERROR  json_invalid         a sidecar the pipeline reads (T1w, bold, sbref, field maps, at any inheritance level) is
                              not valid JSON (2026-11-26, ds002330: "ScanOptions": "PFP\\FS"; pybids / sdcflows then
                              lose or reject the metadata). Dataset- or subject-level files stop the run (they concern
                              every session): write a valid copy into the view, never edit raw files in place.
                              Other JSON files (dwi, T2w, participants.json, ...): WARN.
Dataset: ERROR no dataset_description.json.
Exit status 1 if any ERROR. Reads headers and JSON only (fast); --gzip-test reads every NIfTI: run it in a job.
"""
import argparse
import collections
import gzip
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import task_types  # noqa: E402

ENT = re.compile(r"^sub-[A-Za-z0-9]+(_ses-[A-Za-z0-9]+)?(_[a-z]+-[A-Za-z0-9]+)*_[A-Za-z0-9]+\.(nii\.gz|nii|json|tsv|tsv\.gz|bval|bvec)$")


def nii_header(path):
    """Return (dim, pixdim) or None when the header cannot be read (empty or truncated file)."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(path, "rb") as fh:
            h = fh.read(352)
    except (OSError, EOFError, zlib.error):
        return None
    if len(h) < 348:
        return None
    dim = struct.unpack("<8h", h[40:56])
    pix = struct.unpack("<8f", h[76:108])
    return dim, pix


def xform_codes(path):
    """(qform_code, sform_code), or None when the header cannot be read."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(path, "rb") as fh:
            h = fh.read(256)
    except (OSError, EOFError, zlib.error):
        return None
    return struct.unpack("<2h", h[252:256]) if len(h) >= 256 else None


def gzip_ok(path):
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(1 << 24):
                pass
        return True
    except (OSError, EOFError, zlib.error):
        return False


def visible(d, pattern):
    """Files matching pattern, without hidden files (e.g. download .etag files; pybids ignores them too)."""
    if not d.exists():
        return []
    return sorted(p for p in d.glob(pattern) if not p.name.startswith(".") and p.name.endswith((".nii", ".nii.gz")))


def entities(name):
    return dict(p.split("-", 1) for p in name.split(".")[0].split("_")[:-1] if "-" in p)


def inherited_json(bids, nii):
    """Merge sidecars from the dataset level down to the run (BIDS inheritance principle)."""
    name = nii.name.replace(".nii.gz", "").replace(".nii", "")
    suffix = name.split("_")[-1]
    ent = entities(nii.name)
    keep = {k: v for k, v in ent.items() if k not in ("sub", "ses")}
    levels = [bids, bids / f"sub-{ent['sub']}"]
    if "ses" in ent:
        levels.append(levels[-1] / f"ses-{ent['ses']}")
    levels.append(nii.parent)
    meta = {}
    for d in levels:
        for js in sorted(j for j in d.glob(f"*_{suffix}.json") if not j.name.startswith(".")) if d.exists() else []:
            je = entities(js.name)
            if all(ent.get(k) == v for k, v in je.items() if k in ("sub", "ses")) and \
               all(keep.get(k) == v for k, v in je.items() if k not in ("sub", "ses")) and \
               (js.parent != nii.parent or js.name == name + ".json"):
                try:
                    meta.update(json.loads(js.read_text()))
                except ValueError:
                    pass                        # reported once as json_invalid by main()
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bids", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--gzip-test", action="store_true")
    ap.add_argument("--sessions", nargs="*", help="limit to these sub-X_ses-Y (or sub-X) names")
    ap.add_argument("--task-types", type=Path, help="decision table per task label (written / updated here; "
                    "see tools/task_types.py), normally $DATA_ROOT/task_types.tsv")
    a = ap.parse_args()
    rows, counts = [], collections.Counter()
    seen = {}   # task label -> TaskName values, number of runs, example run

    def flag(level, code, where, detail=""):
        counts[(level, code)] += 1
        rows.append((level, code, str(where), detail))

    if not (a.bids / "dataset_description.json").exists():
        flag("ERROR", "no_dataset_description", a.bids)
    sess_dirs = []
    for sub in sorted(p for p in a.bids.glob("sub-*") if p.is_dir()):
        ses = sorted(p for p in sub.glob("ses-*") if p.is_dir())
        sess_dirs += ses if ses else [sub]
    if a.sessions:
        want = set(a.sessions)
        sess_dirs = [s for s in sess_dirs if s.name in want or s.parent.name in want or
                     f"{s.parent.name}_{s.name}" in want]
    # every sidecar the pipeline reads must be valid JSON (fmap/ files are checked in the session loop below);
    # dataset-level names have no leading entity (T1w.json, task-rest_bold.json), hence the "_" prefix
    used = ("_T1w.json", "_bold.json", "_sbref.json", "_epi.json", "_phasediff.json", "_phase1.json", "_phase2.json",
            "_magnitude.json", "_magnitude1.json", "_magnitude2.json", "_fieldmap.json")
    jdirs = {a.bids} | set(sess_dirs) | {s.parent for s in sess_dirs if s.name.startswith("ses-")}
    jdirs |= {s / m for s in sess_dirs for m in ("anat", "func")}
    for d in sorted(jdirs):
        for js in sorted(d.glob("*.json")) if d.is_dir() else []:
            if js.name.startswith("."):
                continue
            try:
                json.loads(js.read_text())
            except (OSError, ValueError) as e:
                flag("ERROR" if ("_" + js.name).endswith(used) else "WARN", "json_invalid", js, str(e)[:120])
    for sd in sess_dirs:
        anat, func = sd / "anat", sd / "func"
        bolds = visible(func, "*_bold.nii*")
        t1 = visible(anat, "*_T1w.nii*")
        t2 = visible(anat, "*_T2w.nii*")
        fl = visible(anat, "*_FLAIR.nii*")
        if bolds and not t1:
            flag("ERROR", "no_t1w", sd)
        if len(t1) > 1:
            flag("WARN", "multiple_t1w", sd, ", ".join(p.name for p in t1))
        hdr = {p: nii_header(p) for p in t1 + t2 + fl}
        for p in t1 + t2 + fl:
            if hdr[p] is None:
                flag("ERROR", "unreadable_header", p, f"{p.stat().st_size} bytes")
            elif xform_codes(p) == (0, 0):
                flag("ERROR", "no_orientation", p, "qform_code = sform_code = 0")
        t2_used = [p for p in t2 if hdr[p] and max(hdr[p][1][1:4]) < 1.2]
        if t2_used:
            flag("WARN", "t2w_would_be_used", sd, t2_used[0].name)
        fl_used = [p for p in fl if hdr[p] and max(hdr[p][1][1:4]) < 1.2]
        if fl_used and not t2_used:
            flag("WARN", "flair_would_be_used", sd, fl_used[0].name)
        if (t2 or fl) and not t2_used and not fl_used:
            flag("INFO", "t2w_flair_present", sd, "too coarse to be used")
        for d in (anat, func):
            for f in sorted(d.iterdir()) if d.exists() else []:
                if f.is_file() and not f.name.startswith(".") and not ENT.match(f.name):
                    flag("WARN", "non_bids_file", f)
        for img in (t1 + t2 + fl + bolds) if a.gzip_test else []:
            if str(img).endswith(".gz") and not gzip_ok(img):
                flag("ERROR", "gzip", img)
        fmap_meta, has_fmap = [], bool(visible(sd / "fmap", "*"))
        sub_dir = sd.parent if sd.name.startswith("ses-") else sd
        for fj in sorted((sd / "fmap").glob("*.json")) if (sd / "fmap").exists() else []:
            try:
                d = json.loads(fj.read_text())
            except (OSError, ValueError) as e:
                flag("ERROR", "json_invalid", fj, str(e)[:120])
                continue
            it = d.get("IntendedFor"); it = [str(x) for x in ([it] if isinstance(it, str) else (it or []))]
            b0 = d.get("B0FieldIdentifier"); b0 = [str(x) for x in ([b0] if isinstance(b0, str) else (b0 or []))]
            for x in it:
                x2 = x.split("bids::", 1)[1] if x.startswith("bids::") else x
                if not ((sub_dir / x2).exists() or (a.bids / x2).exists()):
                    flag("WARN", "intendedfor_missing_target", fj, x)
            if not it and not b0:
                flag("WARN", "fmap_json_unlinked", fj)
            fmap_meta.append((it, b0))
        for b in bolds:
            h = nii_header(b)
            if h is None:
                flag("ERROR", "unreadable_header", b, f"{b.stat().st_size} bytes")
                continue
            dim, pix = h
            if xform_codes(b) == (0, 0):
                flag("ERROR", "no_orientation", b, "qform_code = sform_code = 0")
            nz, hdr_tr = dim[3], float(pix[4])
            if nz < 10:
                flag("ERROR", "too_few_slices", b, f"{nz} slices")
            if dim[4] < 34:
                flag("ERROR", "run_too_short", b, f"{dim[4]} volumes")
            elif dim[4] < 40:
                flag("WARN", "near_min_volumes", b, f"{dim[4]} volumes (non-steady volumes are dropped before the band-pass)")
            elif dim[4] < 100:
                flag("WARN", "short_run", b, f"{dim[4]} volumes")
            meta = inherited_json(a.bids, b)
            v = seen.setdefault(entities(b.name).get("task", ""), {"names": set(), "n": 0, "example": str(b)})
            v["n"] += 1
            if meta.get("TaskName"):
                v["names"].add(str(meta["TaskName"]))
            if has_fmap:
                rel_sub, rel_root = b.relative_to(sub_dir).as_posix(), b.relative_to(a.bids).as_posix()
                src = meta.get("B0FieldSource"); src = [src] if isinstance(src, str) else (src or [])
                linked = any((x.split("bids::", 1)[1] if x.startswith("bids::") else x) in (rel_sub, rel_root)
                             for it, _ in fmap_meta for x in it) or any(x in src for _, b0 in fmap_meta for x in b0)
                if not linked:
                    # a field map whose IntendedFor names only other modalities (e.g. dwi) is not meant for BOLD
                    named = [x for it, _ in fmap_meta for x in it]
                    if named and not any("/func/" in x or x.startswith("func/") for x in named):
                        flag("WARN", "fmap_for_other_modality", b, f"field maps are intended for {sorted({x.split('/')[-2] for x in named if '/' in x})} only")
                    else:
                        flag("ERROR", "fmap_not_linked", b, "field maps in the session, none linked by IntendedFor or B0FieldSource")
            tr = meta.get("RepetitionTime")
            if tr is not None and not isinstance(tr, (int, float)):
                flag("ERROR", "tr_invalid", b, f"RepetitionTime {tr!r}"[:200])
                tr = None
            elif tr is None:
                flag("ERROR", "no_tr", b)
            if tr is None:
                pass
            elif abs(float(tr) - hdr_tr) > 1e-3 and abs(float(tr) * 1000 - hdr_tr) > 1:
                flag("WARN", "header_tr_differs", b, f"header {hdr_tr} JSON {tr}")
            st = meta.get("SliceTiming")
            if st is None:
                flag("WARN", "no_slicetiming", b)
            elif not isinstance(st, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in st):
                bad = [x for x in st if not isinstance(x, (int, float))][:3] if isinstance(st, list) else st
                flag("ERROR", "slicetiming_invalid", b, f"non-numeric values {bad!r}"[:200])
            else:
                if len(st) != nz:
                    flag("ERROR", "slicetiming_length", b, f"{len(st)} values, {nz} slices")
                if tr is not None and (min(st) < 0 or max(st) >= float(tr)):
                    flag("ERROR", "slicetiming_range", b, f"range {min(st)}..{max(st)}, TR {tr}")
            if not rows or rows[-1][2] != str(b):
                rows.append(("OK", "ok", str(b), ""))

    if seen:   # resting state or task, per task label
        tt = task_types.update(a.task_types, seen) if a.task_types else {
            k: dict(zip(("type", "reason"), task_types.infer(k, v["names"]))) for k, v in seen.items()}
        for lab, v in sorted(seen.items()):
            t, why = tt[lab]["type"], tt[lab].get("reason", "")
            if t == "unclear":
                flag("ERROR", "task_type_unclear", v["example"], f"task-{lab}: {v['n']} runs; {why}; ask, then write "
                     f"rest / task / exclude + source=person in {a.task_types or 'task_types.tsv'}")
            elif t == "task":
                flag("WARN", "task_bold", v["example"], f"task-{lab}: {v['n']} runs; {why}; not part of the resting-state pipeline")
            elif t == "exclude":
                flag("INFO", "task_excluded", v["example"], f"task-{lab}: {v['n']} runs; {why}")
        print("task labels: " + ", ".join(f"{k}={tt[k]['type']}" for k in sorted(seen))
              + (f" (decisions: {a.task_types})" if a.task_types else ""))
    print(f"{a.bids}: {len(sess_dirs)} session dirs checked")
    for (level, code), n in sorted(counts.items()):
        print(f"  {level:5s} {code:22s} {n}")
    for r in [r for r in rows if r[0] == "ERROR"][:15]:
        print("  ", *r, sep="\t")
    if a.report:
        a.report.write_text("level\tcode\tpath\tdetail\n" + "".join("\t".join(r) + "\n" for r in rows))
        print(f"report -> {a.report}")
    sys.exit(1 if any(k[0] == "ERROR" for k in counts) else 0)


if __name__ == "__main__":
    main()
