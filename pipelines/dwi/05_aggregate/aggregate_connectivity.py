"""Aggregate the per-scan SC files of step 04 into one .mat per pipeline x atlas x metric (lab format).

Output structure (same as the lab pipeline's 03_aggregate, one folder level added for the pipeline):
  <output_dir>/<pipeline>/<Atlas>/<Atlas>_<metric>.mat
    - SC:         cell array (Nx1), each cell is an ROI x ROI connectivity matrix
    - subject_id: cell array (Nx1), each cell is 'sub-XXX_ses-YYY'
    - labels:     1 x ROI original atlas label value of each node (added here; same order as the fMRI FC)
    - node_in_dwi_mask: cell array (Nx1), per scan the fraction of each node inside the DWI brain mask; nodes without DWI
                  measurement (< 10% or no voxel) have NaN rows and columns in SC (2026-11-02)
<pipeline> is dsistudio or mrtrix. Scans without a given atlas are left out of that atlas' file.

Usage (inside the QSIRecon container, or any python with numpy/scipy):
  python aggregate_connectivity.py <atlas_sc_root> [output_dir]
<atlas_sc_root> holds sub-*/ses-*/sub-*_ses-*_pipeline-<pipeline>_sc.mat; output_dir defaults to <atlas_sc_root>/aggregate_SC.
Each scan file is read once per atlas, so memory is about n_scans x n_metrics x ROI^2 x 8 bytes for the largest atlas.
"""

import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import scipy.io as sio


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    root = Path(sys.argv[1])
    out_root = Path(sys.argv[2]) if len(sys.argv) >= 3 else root / "aggregate_SC"
    files = defaultdict(list)            # pipeline -> [(session label, path)]
    for f in sorted(root.glob("sub-*/ses-*/sub-*_ses-*_pipeline-*_sc.mat")):
        m = re.match(r"(sub-[^_]+_ses-[^_]+)_pipeline-([a-z]+)_sc\.mat$", f.name)
        if m:
            files[m.group(2)].append((m.group(1), f))
    if not files:
        sys.exit(f"no *_pipeline-*_sc.mat files under {root}")

    for pipe, entries in sorted(files.items()):
        atlases = set()
        for _, f in entries:
            atlases |= {name for name, _, _ in sio.whosmat(str(f)) if name != "info"}
        print(f"{pipe}: {len(entries)} scans, {len(atlases)} atlases")
        for atlas in sorted(atlases):
            per_metric, ids, labels, cover = defaultdict(list), [], None, []
            for ses_label, f in entries:
                d = sio.loadmat(str(f), variable_names=[atlas], squeeze_me=True, struct_as_record=False)
                if atlas not in d:
                    continue
                s = d[atlas]
                lab = np.atleast_1d(s.labels).astype(int)
                if labels is None:
                    labels = lab
                elif not np.array_equal(labels, lab):
                    sys.exit(f"{f}: node labels of {atlas} differ from the other scans")
                ids.append(ses_label)
                cover.append(np.atleast_1d(getattr(s, "node_in_dwi_mask", np.full(len(lab), np.nan))).astype(np.float64)[None, :])
                for metric in s._fieldnames:
                    v = np.asarray(getattr(s, metric))
                    if metric in ("labels", "node_voxels") or v.ndim != 2 or v.shape[0] != v.shape[1] or v.shape[0] != len(lab):
                        continue   # only the NxN matrices are metrics; node_in_dwi_mask is stored with every metric file
                    per_metric[metric].append(v.astype(np.float64))
            out_dir = out_root / pipe / atlas
            out_dir.mkdir(parents=True, exist_ok=True)
            id_cells = np.empty((len(ids), 1), dtype=object)
            for i, x in enumerate(ids):
                id_cells[i, 0] = x
            for metric, mats in sorted(per_metric.items()):
                sc_cells = np.empty((len(mats), 1), dtype=object)
                for i, x in enumerate(mats):
                    sc_cells[i, 0] = x
                out = out_dir / f"{atlas}_{metric}.mat"
                cov_cells = np.empty((len(cover), 1), dtype=object)
                for i, x in enumerate(cover):
                    cov_cells[i, 0] = x
                # temporary file + rename (2026-11-14): a kill while writing never leaves a cut-short .mat
                tmp = out.with_name(out.name + ".part")
                sio.savemat(str(tmp), {"SC": sc_cells, "subject_id": id_cells, "labels": labels[None, :],
                                       "node_in_dwi_mask": cov_cells}, do_compression=True)
                os.replace(tmp, out)
            print(f"  {pipe}/{atlas}: {len(ids)} scans, {len(labels)} nodes, {len(per_metric)} metrics")
    print(f"Done. Output saved to: {out_root}")


if __name__ == "__main__":
    main()
