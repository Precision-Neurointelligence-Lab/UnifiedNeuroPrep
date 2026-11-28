---
name: dsi-studio-tool
description: "This skill should be used for ANY DSI Studio task: SRC and FIB file creation, GQI reconstruction, fiber tracking, connectivity matrix export, DSI or non-shelled q-space data. It contains tested commands, version-dependent file names and checks, so open it before writing DSI Studio commands."
when_to_use: "Example requests: GQI reconstruction in DSI Studio; DSI Studio tractography; export a connectivity matrix from DSI Studio."
---

# dsi-studio-tool

Tested DSI Studio knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
# 1 SRC from preprocessed DWI (eddy-corrected, rotated bvecs)
dsi_studio --action=src --source=dwi_preproc.nii.gz --bval=dwi.bval --bvec=dwi.bvec --output=sub.src.gz
# 2 GQI (method 4), diffusion sampling length ratio 1.25; automatic b-table flip check
dsi_studio --action=rec --source=sub.src.gz --method=4 --param0=1.25 \
  --mask=dwi_brain_mask.nii.gz --check_btable=1 --output=sub.gqi.fib.gz
# 3 whole-brain deterministic tracking + connectivity on a DWI-space atlas
dsi_studio --action=trk --source=sub.gqi.fib.gz --fiber_count=5000000 \
  --turning_angle=35 --step_size=1 --min_length=30 --max_length=250 \
  --output=tracks.tt.gz \
  --connectivity=atlas_dwi.nii.gz --connectivity_value=count,ncount,mean_length,gfa \
  --connectivity_type=end,pass --connectivity_threshold=0
# 4 recount an existing tractogram on another atlas (no re-tracking)
dsi_studio --action=ana --source=sub.gqi.fib.gz --tract=tracks.tt.gz \
  --connectivity=atlas2_dwi.nii.gz --connectivity_value=count --connectivity_threshold=0
# 5 scalar maps
dsi_studio --action=exp --source=sub.gqi.fib.gz --export=gfa,qa,iso
```
Newer DSI Studio versions write `.sz` (SRC) and `.fz` (FIB) instead of `.src.gz` / `.fib.gz`; flag names otherwise the same - check `dsi_studio --version`.

## Outputs and validation
- SRC and FIB exist; FIB contains GFA/QA (export and check: GFA in [0,1], no NaN/Inf; set non-finite voxels to 0 in a local copy and record the count).
- Tractogram count near `--fiber_count` (log lines); lengths 30-250 mm.
- Connectivity: per value/type a `*.connectivity.mat` (matrix `connectivity`, region names `name`) plus network measures text; load with `scipy.io.loadmat`.
```python
import numpy as np, scipy.io as sio
m = sio.loadmat("tracks.tt.gz.atlas_dwi.count.end.connectivity.mat")   # name pattern varies
C = m["connectivity"].astype(float)
assert C.shape[0] == C.shape[1] and np.isfinite(C).all() and (C >= 0).all() and np.allclose(C, C.T)
```
- Node count = atlas labels; missing nodes (outside FOV) recorded separately (NaN), not as zeros.

## Pitfalls
- `--connectivity_threshold` default 0.001 (0.1 % of max) zeroes weak edges; state which threshold each matrix uses.
- Built-in atlases are in template space; pass a DWI-registered atlas for subject matrices.
- Wrong b-table orientation: keep `--check_btable=1` or verify fibre directions.
- GQI sampling length and tracking parameters must be identical across subjects.

## Lessons from UnifiedNeuroPrep runs
- A "multi-shell" scheme has a different b for nearly every direction -> treat as non-shelled; no rounding into shells; model-free reconstruction (GQI) and non-eddy motion model (SHORELine).
- Shell count differs from distinct b-values -> count with the tool's own clustering (MRtrix: b <= 10 = b0, 80 s/mm2 tolerance, >= 3 volumes); b=700 and 760 may be one shell.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `dwi-preprocessing` skill.

## Checklist before answering
1. Read the task for non-default details (acquisition, metadata, versions, population, sites, missing inputs) and
   state the 2-4 that change the plan most as "detail -> decision".
2. Every requested step becomes a concrete command or line of code; never describe a step the code does not do.
   Use the tool the task names.
3. Every required output gets an exact file name (images, tables, JSON, HTML/PNG QC, logs, BIDS derivatives +
   `dataset_description.json`) inside the requested output folder, and one final check verifies that each exists and
   is plausible.
4. Inputs: take every given input as an explicit argument and use it (a given aparc+aseg, mask, confounds TSV or
   transform): never regenerate, derive or swap it for another route. In code, check every argument and file first;
   if one is absent print exactly `Missing required input: <name>` and exit 1 (no bare exception or argv
   IndexError). Check geometry, units and counts and stop on a mismatch; never overwrite a header to force a match.
   Name the 1-3 options that change the result and the default chosen.
5. Coded, not described: every check, log, branch, export, QC page and fallback you mention is in the code; no `...`
   placeholders in commands. Background or Slurm runs: checks run after completion (`sbatch --wait`, a dependent job
   or a separate check script), never right after the submission. Checks fail loudly (assert / exit 1), not with a
   print. Metadata JSON: tool + version, parameters, inputs, output list, timestamp. Float results from an
   integer-typed header: `set_data_dtype(np.float32)`.

Tool choice: use exactly the tool the task names; the UnifiedNeuroPrep route is the default only when the task leaves
the tool open.

## Optional: with the UnifiedNeuroPrep CLI

The DWI route of the UnifiedNeuroPrep repository runs DSI Studio GQI inside QSIRecon and writes structural matrices per atlas when `connectomes` includes `"dsi_studio"` in `[dwi]`:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
./run.sh qc project.toml
```
