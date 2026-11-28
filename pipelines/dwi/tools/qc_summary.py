#!/usr/bin/env python
"""Combine the step-04 QC tables of one dataset into one table and print a per-atlas summary.
Run inside the QSIRecon container (pandas), e.g.:
  apptainer exec --cleanenv -B $SCRATCH $GROUP_HOME/qsirecon-1.2.0.sif \\
      python tools/qc_summary.py $SCRATCH/qsiprep_qsirecon_HPC_pipeline/atlas_sc/ExampleStudy
Writes <atlas_sc_root>/atlas_qc_all.tsv. The summary lists, per atlas: scans, nodes, the smallest number of nodes
present on a DWI grid, the fraction of atlas voxels inside the brain mask, matrix densities, and (if step 04 ran with
LABSTYLE=1) the old lab method's misplacement: median node centroid shift in mm and median per-node Dice.
"""
import glob
import os
import sys

import pandas as pd

root = sys.argv[1]
files = sorted(glob.glob(os.path.join(root, "sub-*", "ses-*", "*_atlas_qc.tsv")))
if not files:
    sys.exit(f"no *_atlas_qc.tsv under {root}")
rows = []
for f in files:
    t = pd.read_table(f)
    t.insert(0, "scan", os.path.basename(f).replace("_atlas_qc.tsv", ""))
    rows.append(t)
q = pd.concat(rows, ignore_index=True)
q.to_csv(os.path.join(root, "atlas_qc_all.tsv"), sep="\t", index=False)
agg = {"scan": "count", "n_labels": "first", "n_present": "min", "frac_atlas_in_brainmask": "mean"}
for c in ("dsi_density_count_end", "dsi_density_count_end_thr0001", "mr_density_sift_radius2_count",
          "labstyle_shift_mm_median", "labstyle_dice_median"):
    if c in q:
        agg[c] = "median"
pd.set_option("display.width", 220)
print(q.groupby("atlas").agg(agg).rename(columns={"scan": "n_scans", "n_present": "min_nodes_present"}).round(3).to_string())
print(f"\n{len(files)} scans -> {os.path.join(root, 'atlas_qc_all.tsv')}")
