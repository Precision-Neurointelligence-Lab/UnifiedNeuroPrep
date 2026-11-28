#!/usr/bin/env python
"""Collect one scan's results into one .mat per pipeline plus a QC table. Run inside the QSIRecon container
(last step of sc_scan.sh).
Usage: collect_sc.py <CATALOG.tsv> <OUT> <SUB> <SES> <DO_DSI 0/1> <DO_MR 0/1> [TCK SIFT2 BRAIN_MASK]

Nodes without DWI measurement (added 2026-11-02, same rule as the fMRI no-signal ROIs): a node with no voxel on the
DWI grid, or with fewer than 10% of its voxels inside the DWI brain mask (outside the DWI field of view, e.g. a cut
cerebellum), gets NaN in its whole row and column of every matrix, instead of 0, which would read as 'no
connection'. The list is in each atlas struct (nodes_no_dwi, label values) and in atlas_qc.tsv.

<OUT>/sub-<SUB>_ses-<SES>_pipeline-dsistudio_sc.mat   one struct per atlas with fields:
    labels        1xN original label value of each node (node order = ascending label value, same as the fMRI FC)
    node_voxels   1xN voxels per node on the DWI grid
    node_in_dwi_mask  1xN fraction of the node's voxels inside the DWI brain mask
    nodes_no_dwi  label values of the nodes without DWI measurement (rows/columns NaN), empty if none
    count_end, count_pass, ncount_end, ncount_pass, mean_length_end, mean_length_pass, gfa_end, gfa_pass
                  NxN raw DSI Studio matrices without threshold (end = both streamline ends in the regions,
                  pass = streamline passes through the regions)
    count_end_thr0001, count_pass_thr0001
                  NxN with DSI Studio's default rule applied: edges below 0.1% of the maximum set to 0
                  (= the QSIRecon / old lab pipeline output)
<OUT>/sub-<SUB>_ses-<SES>_pipeline-mrtrix_sc.mat      same structs, matrix fields:
    radius2_count, sift_radius2_count, sift_invnodevol_radius2_count, radius2_meanlength   (QSIRecon names)
Both files also hold an "info" struct: subject, session, pipeline, creation time, description of the fields.
<OUT>/sub-<SUB>_ses-<SES>_atlas_qc.tsv   one row per atlas: nodes, nodes on the DWI grid, fraction inside the brain
                                         mask, matrix density of each pipeline, and the old-method comparison if run
"""
import datetime
import json
import os
import re
import sys

import nibabel as nib
import numpy as np
import pandas as pd
import scipy.io as sio

CAT, OUT, SUB, SES, DO_DSI, DO_MR = sys.argv[1:7]
TCK_FILE, SIFT_FILE, MASK_FILE = (sys.argv[7:10] + ["-", "-", "-"])[:3]   # the MRtrix run used (info.description), DWI brain mask
MIN_IN_MASK = 0.10
_mr = f"{TCK_FILE} {SIFT_FILE}".lower()
MR_MODEL = "MSMT-CSD" if "msmt" in _mr or "multishell" in _mr else "SS3T-CSD"
MR_ACT = "FSL" if ("act_fsl" in _mr or "act-fsl" in _mr) else "HSVS"
DO_DSI, DO_MR = DO_DSI == "1", DO_MR == "1"
cat = pd.read_table(CAT, dtype={"sha256": str})
DSI_KEYS = [f"{v}_{t}" for v in ("count", "ncount", "mean_length", "gfa") for t in ("end", "pass")]
MR_KEYS = ["radius2_count", "sift_radius2_count", "sift_invnodevol_radius2_count", "radius2_meanlength"]


def names_from_mat(v):
    """'name' in a DSI Studio .mat: a byte string with region names separated by newlines."""
    v = np.asarray(v)
    if v.dtype == np.uint8:
        s = bytes(v.ravel()).decode("utf-8", "ignore")
    else:
        s = "\n".join(str(x) for x in v.ravel())
    return [x.strip().strip("\x00") for x in re.split(r"[\n\r]+", s) if x.strip().strip("\x00")]


def dsi_matrix(path, labels):
    m = sio.loadmat(path)
    mat = np.asarray(m["connectivity"], dtype=np.float64)
    names = names_from_mat(m["name"])
    if len(names) != mat.shape[0]:
        raise ValueError(f"{path}: {len(names)} region names but matrix {mat.shape}")
    pos = {}
    for i, n in enumerate(names):
        if not re.fullmatch(r"v\d+", n):
            raise ValueError(f"{path}: region name {n!r} is not of the form v<label>")
        pos[int(n[1:])] = i
    unknown = set(pos) - set(labels)
    if unknown:
        raise ValueError(f"{path}: labels not in the catalog: {sorted(unknown)[:5]}")
    out = np.zeros((len(labels), len(labels)))
    ti = [k for k, v in enumerate(labels) if v in pos]
    si = [pos[labels[k]] for k in ti]
    out[np.ix_(ti, ti)] = mat[np.ix_(si, si)]
    return out


def mr_matrix(path, n):
    mat = np.loadtxt(path, delimiter=",", ndmin=2)
    if mat.shape[0] > n or mat.shape[0] != mat.shape[1]:
        raise ValueError(f"{path}: matrix {mat.shape} but the atlas has {n} nodes")
    out = np.zeros((n, n))                       # tck2connectome size = largest label present; pad missing trailing nodes
    out[: mat.shape[0], : mat.shape[0]] = mat
    return out


DSI_TAG = "gfa-nan-fix-1"   # DSI Studio done-marker tag, see 04_atlas_sc/sc_scan.sh and tools/fix_fib_nan.py


def is_done(path, sha):
    return os.path.exists(path) and open(path).read().strip() == sha


def density(m):
    iu = np.triu_indices(m.shape[0], 1)
    v = m[iu]
    v = v[np.isfinite(v)]   # edges of measured nodes only
    return float((v > 0).mean()) if v.size else float("nan")


dsi, mr, qc_rows = {}, {}, []
for r in cat.itertuples():
    A, sha = r.name, r.sha256
    labels = [int(x) for x in r.labels.split(",")]
    P = f"{OUT}/atlases/{A}"
    if not os.path.exists(f"{P}_qc.json") or not is_done(f"{P}.sha256", sha):
        continue
    q = json.load(open(f"{P}_qc.json"))
    row = dict(atlas=A, n_labels=q["n_labels"], n_present=q["n_present"], missing_labels=",".join(map(str, q["missing_labels"])),
               frac_atlas_in_brainmask=round(q["frac_atlas_in_brainmask"], 4), min_node_voxels=min(q["node_voxels"]))
    if "labstyle" in q:
        row.update({f"labstyle_{k}": round(v, 4) for k, v in q["labstyle"].items()})
    base = dict(labels=np.array(labels, dtype=np.int32)[None, :], node_voxels=np.array(q["node_voxels"], dtype=np.int32)[None, :])
    # nodes without DWI measurement -> NaN rows / columns
    frac = np.zeros(len(labels))
    if MASK_FILE != "-" and os.path.exists(MASK_FILE) and os.path.exists(f"{P}_dseg.nii.gz"):
        lab = np.rint(np.asanyarray(nib.load(f"{P}_dseg.nii.gz").dataobj)).astype(np.int64)
        mk = np.asanyarray(nib.load(MASK_FILE).dataobj) > 0
        if lab.shape == mk.shape:
            tot = np.bincount(lab.ravel(), minlength=max(labels) + 1)
            inm = np.bincount(lab[mk].ravel(), minlength=max(labels) + 1)
            frac = np.array([inm[v] / tot[v] if tot[v] else 0.0 for v in labels])
    else:
        frac = (np.array(q["node_voxels"]) > 0).astype(float)
    bad = np.flatnonzero((np.array(q["node_voxels"]) == 0) | (frac < MIN_IN_MASK))
    base.update(node_in_dwi_mask=np.round(frac, 4)[None, :], nodes_no_dwi=np.array([labels[i] for i in bad], dtype=np.int32)[None, :])
    row.update(nodes_no_dwi=len(bad), nodes_no_dwi_labels=",".join(str(labels[i]) for i in bad))

    def nan_nodes(s):
        for k, v in s.items():
            if isinstance(v, np.ndarray) and v.ndim == 2 and v.shape[0] == v.shape[1] == len(labels) and len(bad):
                v = v.astype(np.float64, copy=True); v[bad, :] = np.nan; v[:, bad] = np.nan; s[k] = v
        return s
    if DO_DSI and is_done(f"{OUT}/dsistudio/{A}.done", f"{sha} {DSI_TAG}"):
        s = dict(base)
        for k in DSI_KEYS:
            v, t = k.rsplit("_", 1)
            s[k] = dsi_matrix(f"{OUT}/dsistudio/raw/dsi.trk.gz.{A}.{v}.{t}.connectivity.mat", labels)
        for t in ("end", "pass"):
            c = s[f"count_{t}"].copy()
            c[c < 0.001 * c.max()] = 0
            s[f"count_{t}_thr0001"] = c
        dsi[A] = s = nan_nodes(s)
        row.update(dsi_density_count_end=round(density(s["count_end"]), 4), dsi_density_count_end_thr0001=round(density(s["count_end_thr0001"]), 4))
    if DO_MR and is_done(f"{OUT}/mrtrix/{A}.done", sha):
        s = dict(base)
        for k in MR_KEYS:
            s[k] = mr_matrix(f"{OUT}/mrtrix/raw/{A}__{k}.csv", len(labels))
        mr[A] = s = nan_nodes(s)
        row.update(mr_density_sift_radius2_count=round(density(s["sift_radius2_count"]), 4))
    qc_rows.append(row)

now = datetime.datetime.now().isoformat(timespec="seconds")
pre = f"{OUT}/sub-{SUB}_ses-{SES}"
for pipe, d, keys, desc in [
    ("dsistudio", dsi, DSI_KEYS + ["count_end_thr0001", "count_pass_thr0001"],
     "DSI Studio GQI deterministic tracking (QSIRecon 1.2.0 dsi_studio_gqi, 5M streamlines); dsi_studio --action=ana, connectivity_threshold=0; "
     "*_thr0001 = edges < 0.001*max set to 0 (DSI Studio default, identical to QSIRecon output)"),
    ("mrtrix", mr, MR_KEYS,
     f"MRtrix {MR_MODEL} + iFOD2 + ACT({MR_ACT}) + SIFT2 (10M streamlines); tck2connectome -assignment_radial_search 2 -symmetric "
     f"with the atlas registered to this scan (fix for QSIRecon bug #399); tck {TCK_FILE}; SIFT2 weights {SIFT_FILE}")]:
    if not d:
        continue
    info = dict(sub=SUB, ses=SES, pipeline=pipe, created=now, description=desc, metrics=np.array(keys, dtype=object),
                atlas_space_note=("MNI152NLin2009cAsym atlases ($GROUP_HOME/Parcellation/MNI152NLin2009cAsym): QSIPrep 2009c->ACPC; "
                                  "NLin6 atlases: TemplateFlow NLin6->2009c + QSIPrep 2009c->ACPC; one MultiLabel interpolation onto the DWI grid "
                                  "(QSIRecon ConformAtlas + antsApplyTransforms, as QSIRecon does)"),
                node_order="nodes = non-zero atlas label values in ascending order (same as the fMRI FC)")
    tmp = f"{pre}_pipeline-{pipe}_sc.tmp.mat"
    sio.savemat(tmp, {"info": info, **d}, do_compression=True, long_field_names=True)
    os.replace(tmp, f"{pre}_pipeline-{pipe}_sc.mat")
    print(f"{pre}_pipeline-{pipe}_sc.mat: {len(d)} atlases ({', '.join(d)})")
pd.DataFrame(qc_rows).to_csv(f"{pre}_atlas_qc.tsv", sep="\t", index=False)
print(pd.DataFrame(qc_rows).to_string(index=False))
