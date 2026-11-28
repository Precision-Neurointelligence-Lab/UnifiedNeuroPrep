---
name: qsiprep-tool
description: "This skill should be used for ANY QSIPrep or QSIRecon task, even one run: qsiprep participant runs (head-motion model, SHORELine/3dSHORE for non-shelled data, denoising, SDC, output resolution), QSIRecon reconstruction specs per scan, atlases and connectivity outputs, completion checks. It contains UnifiedNeuroPrep's tested defaults for these exact tools, so open it before writing a QSIPrep or QSIRecon command."
when_to_use: "Example requests: preprocess DWI with QSIPrep; choose a reconstruction workflow; DSI or multi-shell data in QSIPrep; structural connectivity from QSIRecon; check QSIPrep outputs."
---

# qsiprep-tool

Tested QSIPrep / QSIRecon knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
BIDS=/data/bids OUT=/data/out WORK=/tmp/w-$$ LIC=/data/license.txt SIF=qsiprep-1.1.1.sif
# 1 pre-flight first (bval/bvec counts, PhaseEncodingDirection, TotalReadoutTime, IntendedFor, shells)
mrinfo $BIDS/sub-01/ses-1/dwi/sub-01_ses-1_dwi.nii.gz \
  -fslgrad $BIDS/sub-01/ses-1/dwi/sub-01_ses-1_dwi.bvec $BIDS/sub-01/ses-1/dwi/sub-01_ses-1_dwi.bval \
  -shell_bvalues -shell_sizes
# 2 optional run filter (leave out a duplicate run)
echo '{"dwi": {"datatype": "dwi", "suffix": "dwi", "run": [1]}}' > filter.json
# 3 head-motion model: shelled (>= 80 % of b>50 volumes on b rounded to 100, >= 6 each) -> eddy
HMC=eddy            # non-shelled / DSI: HMC=3dSHORE (SHORELine) or tensor
# 4 run
apptainer run --cleanenv -B $BIDS:/bids:ro -B $OUT:/out -B $WORK:/work -B $LIC:/opt/license.txt -B $PWD:/bids_filter:ro $SIF \
  /bids /out participant --participant-label 01 --session-id 1 \
  --bids-filter-file /bids_filter/filter.json \
  --output-resolution 1.2 --subject-anatomical-reference sessionwise \
  --hmc-model $HMC --denoise-method dwidenoise --dwi-denoise-window auto \
  --fs-license-file /opt/license.txt -w /work --nprocs 8 --omp-nthreads 7 --mem 32000 \
  --skip-bids-validation
#   (infants: --infant --anat-modality T2w;
#    no field map and no reverse-PE: --force-syn; disable SDC: --ignore fieldmaps)
```
SDC source: field maps found only via `IntendedFor`; a reverse-PE DWI run in the session is used by TOPUP (`--pepolar-method TOPUP` default). FreeSurfer is not a QSIPrep input; it enters at QSIRecon (`--fs-subjects-dir`) for HSVS ACT.

## Outputs and validation
Under `$OUT/sub-01/ses-1/` (take the exact prefix from what was written; `acq-`/`run-` entities survive):
- `dwi/*_space-ACPC_desc-preproc_dwi.nii.gz` + `.bval`/`.bvec` (and `.b`), `dwi/*_desc-brain_mask.nii.gz`, `*desc-image_qc.tsv`, confounds.
- `anat/*_space-ACPC_desc-preproc_T1w.nii.gz`, brain mask, `*from-ACPC_to-MNI152NLin2009cAsym*_xfm.h5` (and inverse).
- HTML report: "Susceptibility distortion correction:" line.
```python
import gzip, struct, glob, sys
def nvol(p):
    h = gzip.open(p).read(348); return struct.unpack("<8h", h[40:56])[4]
for p in glob.glob("/data/out/sub-01/ses-1/dwi/*desc-preproc_dwi.nii.gz"):
    with gzip.open(p) as f:
        while f.read(1 << 24): pass                       # gzip -t equivalent
    nb = len(open(p.replace(".nii.gz", ".bval")).read().split())
    if nvol(p) != nb: sys.exit(f"volume/bval mismatch {p}")
```
Also: no crash files of this attempt in `$OUT/sub-01/log/`; exactly one preprocessed DWI per visit; `.h5` not truncated after preemption; reported SDC = pre-flight source (source present but "None" = FAIL; `--force-syn` session must not report None).

## QSIRecon: canonical steps
```bash
set -euo pipefail
QP=/data/out QR=/data/recon FS=/data/freesurfer LIC=/data/license.txt SIF=qsirecon-1.2.0.sif
DWI=$(ls $QP/sub-01/ses-1/dwi/*space-ACPC_desc-preproc_dwi.nii.gz)
# 1 shells with MRtrix rules (b<=10 = b0; clusters within 80 s/mm2, >= 3 volumes)
mrinfo $DWI -fslgrad ${DWI%.nii.gz}.bvec ${DWI%.nii.gz}.bval -shell_bvalues -shell_sizes
# 2 spec per scan: 1 non-zero shell  -> dsi_studio_gqi + mrtrix_singleshell_ss3t_ACT-hsvs
#                  >= 2 non-zero     -> dsi_studio_gqi + mrtrix_multishell_msmt_ACT-hsvs
#                  no shells         -> dsi_studio_gqi only (CSD needs shells)
# 3 5TT sanity (HSVS, from the session's own FreeSurfer)
5ttgen hsvs $FS/sub-01_ses-1 5tt.mif && mrinfo 5tt.mif -size      # each axis > 100 voxels
# 4 run each spec
for SPEC in dsi_studio_gqi mrtrix_multishell_msmt_ACT-hsvs; do
apptainer run --cleanenv -B $QP:/qsiprep:ro -B $QR:/out -B $FS:/fs:ro -B $LIC:/opt/license.txt -B /tmp:/work $SIF \
  /qsiprep /out participant --participant-label 01 --session-id 1 --input-type qsiprep \
  --recon-spec $SPEC --output-resolution 1.2 --fs-subjects-dir /fs --fs-license-file /opt/license.txt \
  --atlases 4S156Parcels 4S256Parcels 4S456Parcels AAL116 Gordon333Ext Brainnetome246Ext \
  --nprocs 8 --omp-nthreads 7 -w /work/qsirecon_$SPEC
done
```
Tracking defaults kept: MRtrix 10 M iFOD2, 30-250 mm, power 0.33, `-backtrack -crop_at_gmwmi -act`, `tcksift2`; DSI Studio 5 M deterministic, angle 35 deg, step 1 mm, 30-250 mm.

## QSIRecon: outputs and validation
- DSI Studio: GQI FIB (`*.fib.gz`, newer DSI Studio `*.fz`) and tractogram; scalar maps (GFA, QA).
- MRtrix: FODs, tractogram (`*.tck`), SIFT2 weights, mu; recorded command lines contain `tckgen ... -act`.
- Checks: files exist and are non-empty; SIFT2 weight count = streamline count (`tckinfo tracks.tck -count`); the 5TT image brain-sized; QSIRecon's own connectivity matrices are NOT used as final (unregistered/built-in atlases) - recount on DWI-registered atlases (Connectome section of the `mrtrix3-tool` skill).
- A non-zero exit from an ODF/peak report node (needs a display) is acceptable when required outputs exist; `--skip-odf-reports` avoids most.

## More commands and options
- Pin the image (`pennlinc/qsiprep:<version>`; old releases sit under `pennbbl/`), never `latest`; record `apptainer exec $SIF qsiprep --version`. Docker form: `docker run --rm -v $BIDS:/bids:ro -v $OUT:/out -v $WORK:/work -v $LIC:/opt/license.txt pennlinc/qsiprep:<version> /bids /out participant ...` with the same flags.
- Input must be BIDS; DICOM or loose NIfTI go through dcm2niix + BIDS naming first.
- Options not used above: `--anat-only`, `--boilerplate-only` (methods text only), `--unringing-method mrdegibbs|rpg` (rpg for partial-Fourier data), `--b0-threshold` (default 100), `--separate-all-dwis` (no run concatenation), `--distortion-group-merge concat|average|none`, `--eddy-config eddy.json` (e.g. slice-to-volume settings), `--pepolar-method DRBUDDI` or `TOPUP+DRBUDDI`, `--stop-on-first-crash`, `--notrack`.
- Resources: 16-64 GB RAM; the work directory reaches tens of GB. A rerun with the same `-w` reuses finished nodes, so keep it on persistent scratch where preemption is likely; delete it after success.
- Also written: `$OUT/sub-01.html` with `sub-01/figures/`, `dataset_description.json` at the output root.
- Extra sanity check: no NaN/Inf in the preprocessed DWI and a non-empty mask; a quick `dwi2tensor` + `tensor2metric -fa` gives FA in [0, 1] with plausible white-matter values.
- QSIPrep does no modelling: tensors, CSD, tractography and connectomes are QSIRecon / MRtrix3 / DIPY steps.

## Lessons from UnifiedNeuroPrep runs
- A "multi-shell" scheme has a different b for nearly every direction -> treat as non-shelled; no rounding into shells; model-free reconstruction (GQI) and non-eddy motion model (SHORELine).
- No readout time -> fill only from documented fields or protocol rule, record it; readout time equal to the echo spacing is a units/metadata error (field ~100x off).
- `IntendedFor` points to a missing/renamed run after a view rebuild -> SDC silently skipped; re-verify every link in the final view.
- Field map only linked by `B0FieldIdentifier`/`B0FieldSource` -> some tools (QSIPrep 1.1.1) use `IntendedFor` only: add it or record "no SDC".
- Requested fieldmap-less SyN but the report says no correction -> verify the flag is actually used (`--force-syn`); always compare reported SDC with the expected source.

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

The DWI route of the UnifiedNeuroPrep repository runs the pre-flight, QSIPrep per session, the per-scan QSIRecon choice and the structural matrices:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml        # pre-flight findings in <out>/dwi/preflight.tsv
./run.sh run project.toml
./run.sh triage project.toml
./run.sh qc project.toml
```
