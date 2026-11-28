#!/usr/bin/env python3
"""Pre-flight check of a sessions config's raw DWI data BEFORE anything is submitted (added 2026-11-02, after the
fMRI pipeline's tools/check_raw_bids.py). QSIPrep reads its inputs when a job starts, so problems found here are
cheaper than failed jobs: fix or decide on every ERROR first.

usage: check_raw_dwi.py <sessions.tsv> [--report preflight.tsv] [--rows 1,2,...] [--gzip-test]
Run inside the QSIRecon container (nibabel): apptainer exec <qsirecon.sif> python tools/check_raw_dwi.py ...

Per DWI run (JSON sidecars merged with BIDS inheritance: dataset > subject > session > run level):
  ERROR  unreadable_header     NIfTI header cannot be read (empty or truncated file)
  ERROR  gzip                  (--gzip-test) the file does not decompress completely (truncated at the source)
  ERROR  no_bval / no_bvec     gradient file missing
  ERROR  bval_count / bvec_count  entries != volumes (or bvec not 3 rows)
  ERROR  no_b0                 no volume with b <= 50 (no reference for registration, eddy and the models)
  WARN   bvec_norm             a b > 50 direction is not a unit vector (|norm - 1| > 0.05)
  ERROR  too_few_volumes       fewer than 7 volumes (no tensor/FOD fit possible)
  ERROR  no_run_sidecar        the DWI has no JSON of its own (only inherited ones): QSIPrep 1.1.1 reads the run's own
                               sidecar for the eddy/topup inputs and fails after ~40 min; tools/make_dwi_view.py
                               --dwi-json writes per-run sidecars
  ERROR  no_phase_encoding     PhaseEncodingDirection missing: eddy cannot run
  WARN   no_readout_time       neither TotalReadoutTime nor EffectiveEchoSpacing: QSIPrep uses a default readout time;
                               the lab metadata patch fills it only for known ExampleStudy protocols
  INFO   shells                number of non-zero shells (b rounded to 100) -> MRtrix spec SS3T (1) or MSMT (>= 2)
Per session:
  ERROR  no_t1w                no T1w (make_config.sh already leaves such sessions out)
  WARN   multiple_t1w          more than one T1w: QSIPrep averages them, and step 02 gives all of them to recon-all,
                               so both use the same anatomy; check that they are all usable
  INFO   multiple_dwi          more than one DWI run: QSIPrep concatenates them (same acquisition expected)
  WARN   dwi_shapes_differ     the DWI runs of a session differ in matrix or voxel size: check before concatenation
Distortion correction (SDC) sources of a DWI run, as QSIPrep finds them: a field map whose IntendedFor names the run
(or whose B0FieldIdentifier = the run's B0FieldSource), or another DWI run of the session with the opposite phase
encoding (TOPUP / DRBUDDI). The QC (tools/qc_dwi.py) later compares this with what QSIPrep did.
  ERROR  intendedfor_missing_dwi  a field-map IntendedFor names a DWI file that is not there: a renamed or re-viewed
                               BIDS tree broke the link and QSIPrep silently skips SDC (the fMRI SUDMEX-CONN lesson)
  ERROR  fmap_not_linked       field maps of the session name DWI files, but not this run
  WARN   intendedfor_missing_target  IntendedFor names a missing non-DWI file (harmless if that run was not downloaded)
  INFO   fmap_for_other_modality the session's field maps are meant for BOLD only: no SDC for DWI, by design
  INFO   sdc_source            what SDC QSIPrep can use for this run (field map, reverse phase encoding, none)
  ERROR  json_invalid          a sidecar QSIPrep reads (dwi, T1w, field maps, sbref; dataset, subject or session level) is
                               not valid JSON: its metadata would be skipped silently (2026-11-26, fMRI lesson 103,
                               "ScanOptions": "PFP\\FS"); write a valid copy into the view, never edit raw files in place
Exit status 1 if any ERROR.
"""
import argparse
import gzip
import json
import re
import sys
import zlib
from pathlib import Path

import nibabel as nib
import numpy as np

EXP = {"$SCRATCH": "SCRATCH", "$GROUP_HOME": "GROUP_HOME", "$HOME": "HOME", "$OAK": "OAK"}


def expand(p):
    import os
    for k, v in EXP.items():
        p = p.replace(k, os.environ.get(v, k))
    return p


def entities(name):
    return dict(re.findall(r"([a-zA-Z]+)-([a-zA-Z0-9]+)", name.split(".")[0]))


def inherited_json(nii: Path, bids: Path) -> dict:
    """BIDS inheritance: every JSON from the dataset root down whose entities are a subset of the file's."""
    ent = entities(nii.name)
    suffix = nii.name.split(".")[0].split("_")[-1]
    out = {}
    levels = [bids, nii.parent.parent.parent, nii.parent.parent, nii.parent]
    seen = set()
    for d in levels:
        for j in sorted(d.glob(f"*{suffix}.json")):
            if j in seen:
                continue
            seen.add(j)
            je = entities(j.name)
            if all(ent.get(k) == v for k, v in je.items()):
                try:
                    out.update(json.load(open(j)))
                except Exception:
                    pass
    return out


USED_JSON = ("_dwi.json", "_T1w.json", "_sbref.json", "_epi.json", "_phasediff.json", "_phase1.json", "_phase2.json",
             "_magnitude.json", "_magnitude1.json", "_magnitude2.json", "_fieldmap.json")


def sdc_sources(bids: Path, sub: str, ses: str, dwi: Path, meta: dict):
    """(sources, problems): SDC sources QSIPrep can use for this DWI run, and link problems [(level, code, msg)]."""
    sd = bids / f"sub-{sub}" / f"ses-{ses}"
    src, probs = [], []
    rel = f"ses-{ses}/dwi/{dwi.name}"
    fmaps = sorted((sd / "fmap").glob("*.json"))
    any_dwi_target = False
    for j in fmaps:
        try:
            m = json.load(open(j))
        except Exception:
            continue
        tgt = m.get("IntendedFor") or []
        tgt = [tgt] if isinstance(tgt, str) else tgt
        for t in tgt:
            tt = t.split(":", 1)[-1].lstrip("/")
            exists = (bids / f"sub-{sub}" / tt).exists() or (bids / tt).exists()
            if "/dwi/" in f"/{tt}":
                any_dwi_target = True
                if not exists:
                    probs.append(("ERROR", "intendedfor_missing_dwi", f"{j.name} -> {t}"))
            elif not exists:
                probs.append(("WARN", "intendedfor_missing_target", f"{j.name} -> {t}"))
            if tt.endswith(rel) and exists:
                src.append(f"fieldmap {j.name}")
        if m.get("B0FieldIdentifier") and m.get("B0FieldIdentifier") == meta.get("B0FieldSource"):
            src.append(f"fieldmap {j.name} (B0FieldIdentifier)")
    pe = meta.get("PhaseEncodingDirection", "")
    for other in sorted((sd / "dwi").glob("*_dwi.nii*")):
        if other == dwi:
            continue
        ope = inherited_json(other, bids).get("PhaseEncodingDirection", "")
        if pe and ope and ope.rstrip("-") == pe.rstrip("-") and ope != pe:
            src.append(f"reverse phase-encoded DWI {other.name}")
    if fmaps and not src:
        if any_dwi_target:
            probs.append(("ERROR", "fmap_not_linked", f"{len(fmaps)} field-map JSONs name DWI files, none this run"))
        else:
            probs.append(("INFO", "fmap_for_other_modality", "field maps meant for other data only: no SDC for DWI"))
    return src, probs


def gzip_ok(path: Path) -> bool:
    try:
        with gzip.open(path, "rb") as f:
            while f.read(1 << 24):
                pass
        return True
    except (OSError, EOFError, zlib.error):
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--rows", default="", help="comma-separated config rows (default all)")
    ap.add_argument("--gzip-test", action="store_true")
    a = ap.parse_args()
    lines = [l.rstrip("\n").split("\t") for l in open(a.config) if l.strip()][1:]
    # run_all.sh passes a comma list (lib/common.sh normalize_rows turns ROWS=<file> into one; 2026-11-10 a file path
    # reached this point and stopped with a ValueError)
    try:
        rows = [int(x) for x in a.rows.split(",") if x.strip()] or list(range(1, len(lines) + 1))
    except ValueError:
        ap.error(f"--rows must be config rows like 1,3,7 (got {a.rows[:80]!r}); for a file use ROWS=<file> in run_all.sh")
    bad = [r for r in rows if not 0 < r <= len(lines)]
    if bad:
        ap.error(f"--rows {bad[:10]} not in {a.config} ({len(lines)} rows)")
    found = []

    def add(level, code, row, sub, ses, f, msg):
        found.append((level, code, row, sub, ses, f, msg))

    for r in rows:
        sub, ses, bids = lines[r - 1][0], lines[r - 1][1], Path(expand(lines[r - 1][2]))
        sd = bids / f"sub-{sub}" / f"ses-{ses}"
        for d in (bids, bids / f"sub-{sub}", sd, sd / "anat", sd / "dwi", sd / "fmap"):
            for j in sorted(d.glob("*.json")) if d.is_dir() else []:
                if ("_" + j.name).endswith(USED_JSON):   # dataset level: T1w.json, dwi.json
                    try:
                        json.load(open(j))
                    except (OSError, ValueError) as e:
                        add("ERROR", "json_invalid", r, sub, ses, str(j), str(e)[:120])
        t1s = sorted((sd / "anat").glob("*_T1w.nii*"))
        if not t1s:
            add("ERROR", "no_t1w", r, sub, ses, str(sd / "anat"), "no T1w")
        elif len(t1s) > 1:
            add("WARN", "multiple_t1w", r, sub, ses, ",".join(t.name for t in t1s), f"{len(t1s)} T1w images, all are used")
        dwis = sorted((sd / "dwi").glob("*_dwi.nii*"))
        if len(dwis) > 1:
            add("INFO", "multiple_dwi", r, sub, ses, ",".join(d.name for d in dwis), f"{len(dwis)} DWI runs, QSIPrep concatenates them")
        shapes = set()
        for dwi in dwis:
            stem = dwi.name.split(".")[0]
            try:
                img = nib.load(str(dwi))
                shp, zooms = img.shape, img.header.get_zooms()
            except Exception as e:
                add("ERROR", "unreadable_header", r, sub, ses, dwi.name, str(e)[:120]); continue
            nvol = shp[3] if len(shp) == 4 else 1
            shapes.add((tuple(shp[:3]), tuple(round(float(z), 3) for z in zooms[:3])))
            if a.gzip_test and dwi.name.endswith(".gz") and not gzip_ok(dwi):
                add("ERROR", "gzip", r, sub, ses, dwi.name, "truncated gzip")
            if nvol < 7:
                add("ERROR", "too_few_volumes", r, sub, ses, dwi.name, f"{nvol} volumes")
            bval, bvec = dwi.with_name(stem + ".bval"), dwi.with_name(stem + ".bvec")
            bv = None
            if not bval.exists():
                add("ERROR", "no_bval", r, sub, ses, dwi.name, "missing .bval")
            else:
                bv = np.array(open(bval).read().split(), float)
                if len(bv) != nvol:
                    add("ERROR", "bval_count", r, sub, ses, bval.name, f"{len(bv)} b-values, {nvol} volumes")
                if not (bv <= 50).any():
                    add("ERROR", "no_b0", r, sub, ses, bval.name, "no b <= 50 volume")
                nsh = len({int((b + 50) // 100) for b in bv if b > 50})
                add("INFO", "shells", r, sub, ses, bval.name, f"{nsh} non-zero shell(s), max b {bv.max():.0f}")
            if not bvec.exists():
                add("ERROR", "no_bvec", r, sub, ses, dwi.name, "missing .bvec")
            else:
                vec = np.array([l.split() for l in open(bvec) if l.strip()], float)
                if vec.shape[0] != 3 or vec.shape[1] != nvol:
                    add("ERROR", "bvec_count", r, sub, ses, bvec.name, f"shape {vec.shape}, {nvol} volumes")
                elif bv is not None and len(bv) == nvol:
                    n = np.linalg.norm(vec[:, bv > 50], axis=0)
                    if len(n) and np.abs(n - 1).max() > 0.05:
                        add("WARN", "bvec_norm", r, sub, ses, bvec.name, f"norm range {n.min():.3f}-{n.max():.3f}")
            meta = inherited_json(dwi, bids)
            if not (dwi.parent / (dwi.name.split(".nii")[0] + ".json")).exists():
                add("ERROR", "no_run_sidecar", r, sub, ses, dwi.name, "no own JSON sidecar (QSIPrep does not use inherited ones here)")
            if not meta.get("PhaseEncodingDirection"):
                add("ERROR", "no_phase_encoding", r, sub, ses, dwi.name, "PhaseEncodingDirection missing")
            if not (meta.get("TotalReadoutTime") or meta.get("EffectiveEchoSpacing")):
                add("WARN", "no_readout_time", r, sub, ses, dwi.name, "no TotalReadoutTime / EffectiveEchoSpacing")
            src, probs = sdc_sources(bids, sub, ses, dwi, meta)
            for lvl, code, msg in probs:
                add(lvl, code, r, sub, ses, dwi.name, msg)
            add("INFO", "sdc_source", r, sub, ses, dwi.name, "; ".join(src) if src else "none (QSIPrep runs without SDC)")
        if len(shapes) > 1:
            add("WARN", "dwi_shapes_differ", r, sub, ses, "", str(sorted(shapes)))

    n_err = sum(f[0] == "ERROR" for f in found)
    n_warn = sum(f[0] == "WARN" for f in found)
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        with open(a.report, "w") as fh:
            fh.write("level\tcode\trow\tsub\tses\tfile\tmessage\n")
            fh.writelines("\t".join(map(str, f)) + "\n" for f in found)
    codes = {}
    for f in found:
        if f[0] != "INFO":
            codes[(f[0], f[1])] = codes.get((f[0], f[1]), 0) + 1
    print(f"pre-flight: {len(rows)} sessions, {n_err} ERROR, {n_warn} WARN" + (f" -> {a.report}" if a.report else ""))
    for (lvl, code), n in sorted(codes.items()):
        print(f"  {lvl:5s} {code}: {n}")
    shells = {}
    for f in found:
        if f[1] == "shells":
            k = f[6].split(",")[0]
            shells[k] = shells.get(k, 0) + 1
    for k, n in sorted(shells.items()):
        print(f"  INFO  {k}: {n} runs")
    sdc = {}
    for f in found:
        if f[1] == "sdc_source":
            k = "none" if f[6].startswith("none") else f[6].split(" ")[0] + " " + f[6].split(" ")[1]
            sdc[k] = sdc.get(k, 0) + 1
    for k, n in sorted(sdc.items()):
        print(f"  INFO  SDC source {k}: {n} runs")
    sys.exit(1 if n_err else 0)


if __name__ == "__main__":
    main()
