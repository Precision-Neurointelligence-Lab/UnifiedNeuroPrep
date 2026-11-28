#!/usr/bin/env python3
"""
Step 8b: one table per atlas from the per-session outputs of smri_mni.py (one row per session).

  <out>/tables/<DS>_sMRI_cortex_Schaefer<N>.csv     surface numbers per Schaefer parcel (N = 100, 200, 300, 400):
        <hemi>_<parcel>_ThickAvg (mm), _SurfArea (mm2), _GrayVol (mm3) for every parcel, plus <hemi>_NumVert,
        <hemi>_SurfArea_total, <hemi>_MeanThickness (area-weighted). The FreeSurfer medial-wall row is dropped.
  <out>/tables/<DS>_sMRI_roivol_<Atlas>.csv         per ROI of every fMRI atlas: <roi>_vol_total_mm3 (ROI volume in the
        subject, Jacobian of the MNI -> native mapping) and <roi>_vol_gm_mm3 (GM-probability weighted). roi_NNN are
        the same columns as in the fMRI ROI time series of that atlas (sorted label values). For subcortical ROIs use
        vol_total (deep grey matter has low tissue-class GM probability); for cortex prefer the surface numbers.
  <out>/tables/<DS>_sMRI_qc.csv                      registration QC per session (smri_mni.py qc.tsv)
  <out>/tables/roi_labels/<Atlas>_roi_labels.csv     roi_NNN -> label value (same file as step 2)
Combine any cortical table with any subcortical set at use time (rows match on `session`).
Usage: aggregate_smri.py --data-root D --ds <DS> [--out-dir D/smri_mni]
"""
import argparse
import os
from pathlib import Path

import numpy as np
import pandas as pd

SCHAEFER = [100, 200, 300, 400]


def stats(path):
    cols, rows = None, []
    for line in open(path):
        if line.startswith("# ColHeaders"):
            cols = line.split()[2:]
        elif not line.startswith("#") and line.strip():
            rows.append(line.split())
    d = pd.DataFrame(rows, columns=cols)
    return d[~d.StructName.str.contains("Medial_Wall|Background|unknown", case=False)]


def write(df, path):
    tmp = path.with_name(path.name + ".part")
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--ds", required=True)
    ap.add_argument("--out-dir", type=Path)
    a = ap.parse_args()
    out = a.out_dir or a.data_root / "smri_mni"
    tdir = out / "tables"
    (tdir / "roi_labels").mkdir(parents=True, exist_ok=True)
    tags = sorted(p.parent.name for p in (out / "sessions").glob("*/done"))
    nofs = sum((out / "sessions" / t / "no_freesurfer").exists() for t in tags)
    print(f"{len(tags)} finished sessions" + (f", {nofs} without FreeSurfer (left out of the cortex tables)" if nofs else ""))
    if not tags:   # e.g. no session of the dataset has FreeSurfer (no_freesurfer_sessions.tsv covers all): no tables
        for f in tdir.glob(f"{a.ds}_sMRI_*.csv"):   # stale or empty tables of an earlier attempt
            f.unlink()
        print(f"no session finished step 8 (see failures_task*.tsv): no tables written to {tdir}")
        return
    ids = lambda t: {"session": t, "sub": t.split("_ses-")[0], "ses": "ses-" + t.split("_ses-")[1]}
    for n in SCHAEFER:
        atl = f"Schaefer2018_{n}Parcels_7Networks_order"
        rows = []
        for t in tags:
            if not (out / "sessions" / t / f"lh.{atl}.stats").exists():   # no FreeSurfer for this session (no_freesurfer marker)
                continue
            r = ids(t)
            for h in ("lh", "rh"):
                d = stats(out / "sessions" / t / f"{h}.{atl}.stats")
                area = d.SurfArea.astype(float).to_numpy()
                th = d.ThickAvg.astype(float).to_numpy()
                r[f"{h}_NumVert"] = int(d.NumVert.astype(int).sum())
                r[f"{h}_SurfArea_total"] = float(area.sum())
                r[f"{h}_MeanThickness"] = round(float(np.average(th, weights=area)), 5)
                for _, x in d.iterrows():
                    nm = x.StructName.replace("7Networks_", "")
                    r[f"{h}_{nm}_ThickAvg"] = float(x.ThickAvg)
                    r[f"{h}_{nm}_SurfArea"] = float(x.SurfArea)
                    r[f"{h}_{nm}_GrayVol"] = float(x.GrayVol)
            rows.append(r)
        if rows:
            write(pd.DataFrame(rows), tdir / f"{a.ds}_sMRI_cortex_Schaefer{n}.csv")
        else:   # no session with FreeSurfer: no cortex table (an empty CSV breaks every reader)
            (tdir / f"{a.ds}_sMRI_cortex_Schaefer{n}.csv").unlink(missing_ok=True)
    allv = pd.concat([pd.read_csv(out / "sessions" / t / "roi_volumes.tsv", sep="\t").assign(session=t) for t in tags])
    for atlas, g in allv.groupby("atlas"):
        w = g.pivot(index="session", columns="roi", values=["vol_total_mm3", "vol_gm_mm3"])
        w.columns = [f"{roi}_{kind[:-4]}_mm3".replace("_mm3_mm3", "_mm3") for kind, roi in w.columns]
        w = w[sorted(w.columns, key=lambda c: (c.split("_")[1], c))]
        idf = pd.DataFrame([ids(t) for t in w.index])
        write(pd.concat([idf, w.reset_index(drop=True)], axis=1), tdir / f"{a.ds}_sMRI_roivol_{atlas}.csv")
        lab = g[g.session == g.session.iloc[0]][["roi", "label_value"]].rename(columns={"roi": "roi_col"})
        write(lab, tdir / "roi_labels" / f"{atlas}_roi_labels.csv")
    qc = pd.concat([pd.read_csv(out / "sessions" / t / "qc.tsv", sep="\t") for t in tags])
    write(qc, tdir / f"{a.ds}_sMRI_qc.csv")
    print(f"tables -> {tdir}: 4 cortical, {allv.atlas.nunique()} ROI-volume, QC (Dice median {qc.iloc[:, 1].median():.3f}, "
          f"min {qc.iloc[:, 1].min():.3f})")


if __name__ == "__main__":
    main()
