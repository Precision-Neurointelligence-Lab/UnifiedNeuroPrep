#!/usr/bin/env python3
"""FreeSurfer *.stats -> one feature table per atlas, one row per session.

usage: fs_feature_tables.py <root> <out_dir> [--atlases aseg,aparc,...] [--metrics default|all]
                            [--naming finaldata|lab] [--sessions <file with session dir names>]

<root> holds one directory per session, named sub-<S>_ses-<T> (any name works, it is reported as session_dir),
with the FreeSurfer stats in either layout:
  <dir>/stats/<file>.stats   FreeSurfer subject dir, this pipeline's freesurfer_min/, or a fMRIPrep sourcedata copy
  <dir>/fs_<file>.stats      staging copies made by a data organizer (<tag>/fs_<file>.stats)
Atlases: aseg, wmparc, brainvol (segmentation/volume stats) and any surface atlas with ?h.<atlas>.stats:
recon-all writes aparc (Desikan-Killiany), aparc.a2009s (Destrieux), aparc.DKTatlas, aparc.pial, BA_exvivo,
BA_exvivo.thresh; annot_stats.sh adds e.g. Schaefer2018_100Parcels_7Networks_order.
Output: <out_dir>/fs_<atlas>.csv with session_dir, bids_sub, bids_ses, source_dir, then features. Official IDs
(subject_id/time_id) and the integer indices are attached later by the dataset adapter / organize_dataset.py.

--naming finaldata (default) = the columns of the organized feature tables (mri_features_neurowm_fs7_*.csv)
  segmentation: measure_<Measure short name> (BrainSegVol, eTIV, ...), <StructName>_volume_mm3
  surface     : <hemi>_<NumVert|WhiteSurfArea|MeanThickness> from '# Measure Cortex' lines,
                <hemi>_<region>_<SurfArea|GrayVol|ThickAvg> (default) or all 9 columns of the stats file (--metrics all)
--naming lab = the lab's <DS>_freesurfer_stats_all.csv style (aggregate_fs_stats.py gives that exact 277-column table)
  aseg_<short>, aseg_vol_<StructName>, <hemi>_cortex_<...>, <hemi>_<area|gmvol|thick|...>_<region>
Rows labelled 'unknown', 'Unknown', 'Medial_Wall' or 'Background+FreeSurfer_Defined_Medial_Wall' are not regions
and are dropped from surface atlases.
"""
import argparse
import csv
import re
import sys
from pathlib import Path

DEFAULT_ATLASES = "aseg,aparc,aparc.a2009s,aparc.DKTatlas,BA_exvivo"
DEFAULT_METRICS = ["SurfArea", "GrayVol", "ThickAvg"]
LAB_METRIC = {"NumVert": "numvert", "SurfArea": "area", "GrayVol": "gmvol", "ThickAvg": "thick", "ThickStd": "thickstd",
              "MeanCurv": "meancurv", "GausCurv": "gauscurv", "FoldInd": "foldind", "CurvInd": "curvind"}
NOT_REGIONS = {"unknown", "Unknown", "Medial_Wall", "Background+FreeSurfer_Defined_Medial_Wall", "???"}
SEG_ATLASES = {"aseg", "wmparc", "brainvol"}


def parse_stats(path):
    """-> (measures [(group, short, value)], column names, rows [dict])"""
    measures, cols, rows = [], None, []
    for line in Path(path).read_text().splitlines():
        if line.startswith("# Measure"):
            p = [x.strip() for x in line[len("# Measure"):].split(",")]
            measures.append((p[0], p[1], float(p[3])))
        elif line.startswith("# ColHeaders"):
            cols = line.split()[2:]
        elif line.strip() and not line.startswith("#") and cols:
            rows.append(dict(zip(cols, line.split())))
    return measures, cols, rows


def find_stats(d, name):
    for p in (d / "stats" / f"{name}.stats", d / f"fs_{name}.stats"):
        if p.exists():
            return p
    return None


def seg_features(path, naming):
    m, _, rows = parse_stats(path)
    f = {}
    for _, short, v in m:
        f[f"measure_{short}" if naming == "finaldata" else f"aseg_{short}"] = v
    for r in rows:
        if "StructName" in r and "Volume_mm3" in r:
            n = r["StructName"]
            f[f"{n}_volume_mm3" if naming == "finaldata" else f"aseg_vol_{n}"] = float(r["Volume_mm3"])
    return f


def surf_features(path, hemi, naming, metrics):
    m, cols, rows = parse_stats(path)
    f = {}
    for group, short, v in m:
        if group == "Cortex":
            f[f"{hemi}_{short}" if naming == "finaldata" else f"{hemi}_cortex_{short}"] = v
    use = [c for c in cols if c != "StructName"] if metrics == "all" else DEFAULT_METRICS
    for r in rows:
        n = r["StructName"]
        if n in NOT_REGIONS:
            continue
        for c in use:
            key = f"{hemi}_{n}_{c}" if naming == "finaldata" else f"{hemi}_{LAB_METRIC.get(c, c.lower())}_{n}"
            f[key] = float(r[c])
    return f


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--atlases", default=DEFAULT_ATLASES)
    ap.add_argument("--metrics", choices=["default", "all"], default="default")
    ap.add_argument("--naming", choices=["finaldata", "lab"], default="finaldata")
    ap.add_argument("--sessions", type=Path, help="optional file listing session dir names to include")
    a = ap.parse_args()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    dirs = sorted(p for p in a.root.iterdir() if p.is_dir())
    if a.sessions:
        keep = set(a.sessions.read_text().split())
        dirs = [d for d in dirs if d.name in keep]
    for atlas in [x.strip() for x in a.atlases.split(",") if x.strip()]:
        out, missing = [], 0
        for d in dirs:
            mm = re.fullmatch(r"sub-(.+?)_ses-(.+)", d.name)
            row = {"session_dir": d.name, "bids_sub": mm.group(1) if mm else "", "bids_ses": mm.group(2) if mm else "",
                   "source_dir": str(d)}
            if atlas in SEG_ATLASES:
                p = find_stats(d, atlas)
                if p is None:
                    missing += 1
                    continue
                row.update(seg_features(p, a.naming))
            else:
                ps = {h: find_stats(d, f"{h}.{atlas}") for h in ("lh", "rh")}
                if None in ps.values():
                    missing += 1
                    continue
                for h, p in ps.items():
                    row.update(surf_features(p, h, a.naming, a.metrics))
            out.append(row)
        if not out:
            print(f"{atlas}: no session has its stats file, skipped", file=sys.stderr)
            continue
        cols = list(out[0])
        for r in out[1:]:
            cols += [k for k in r if k not in cols]
        dst = a.out_dir / f"fs_{atlas}.csv"
        with open(dst, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, restval="NA")
            w.writeheader()
            w.writerows(out)
        print(f"{atlas}: {len(out)} sessions x {len(cols) - 4} features -> {dst} (missing stats: {missing})")


if __name__ == "__main__":
    main()
