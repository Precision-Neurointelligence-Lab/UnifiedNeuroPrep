---
name: fmriprep-tool
description: "This skill should be used for ANY fMRIPrep, sMRIPrep or XCP-D task, even one run: fmriprep participant command lines (--output-spaces, --fs-license-file, --anat-only, --fs-no-reconall, --cifti-output, --use-syn-sdc, work dir, threads/memory), reusing derivatives, confounds TSV columns, xcp_d denoising, outputs and completion checks. It contains UnifiedNeuroPrep's tested per-visit defaults and known release bugs, so open it before writing an fMRIPrep command."
when_to_use: "Example requests: run fMRIPrep on a BIDS dataset; anatomical-only fMRIPrep; choose output spaces; field-map-less SDC; denoise fMRIPrep outputs with XCP-D; check that fMRIPrep finished."
---

# fmriprep-tool

Tested fMRIPrep / XCP-D knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
BIDS=/data/bids; OUT=/data/out; LIC=/data/license.txt; IMG=fmriprep-25.1.3.sif
SUB=01; SES=1; TAG=sub-${SUB}_ses-${SES}; WORK=/tmp/w/$TAG          # short work path (< ~210 chars in FreeSurfer)
mkdir -p $OUT/filters $OUT/runs/$TAG $WORK
# 1. one filter per visit; every value a STRING; drop "session" from "fmap" for fMRIPrep >= 25.2
cat > $OUT/filters/$TAG.json <<EOF
{"t1w":{"session":"$SES"},"t2w":{"session":"$SES"},"flair":{"session":"$SES"},
 "bold":{"session":"$SES"},"sbref":{"session":"$SES"},"fmap":{"session":"$SES"}}
EOF
touch $WORK/start.stamp
# 2. run (fMRI); anatomy-only: replace --task-id rest by --anat-only
apptainer run --cleanenv -B $BIDS:$BIDS:ro -B $OUT -B $WORK -B $LIC $IMG \
  $BIDS $OUT/runs/$TAG participant --participant-label $SUB \
  --bids-filter-file $OUT/filters/$TAG.json --fs-license-file $LIC -w $WORK \
  --nthreads 8 --omp-nthreads 4 --mem-mb 30000 --skip-bids-validation \
  --task-id rest --output-spaces MNI152NLin6Asym:res-2 --ignore t2w flair --no-submm-recon
echo "exit=$?"
```

## Outputs and validation
- `runs/$TAG/dataset_description.json` (BIDS derivative, `GeneratedBy` fMRIPrep version); report `sub-01.html` or split `sub-01_ses-1_anat.html` + `_func.html` (both forms = success).
- Per BOLD run in `sub-01/ses-1/func/`: `*_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz` (+ JSON with RepetitionTime), `*_desc-brain_mask.nii.gz`, `*_desc-confounds_timeseries.tsv` + JSON. A run is done only when all three exist.
- Anatomy (`sub-01/anat/` or `ses-1/anat/`): `*_desc-preproc_T1w`, `*_desc-brain_mask`, `*_dseg`, `*_label-GM_probseg`, `*_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5`, MNI T1w.
- FreeSurfer in `runs/$TAG/sourcedata/freesurfer/sub-01`: done = no `sub-01/scripts/recon-all.error`, normal log end, `mri/aparc+aseg.mgz`, 19 stats files, `recon-all.log` showing `-noT2pial -noFLAIRpial`.
```bash
find $OUT/runs/$TAG/sub-$SUB/log -name 'crash-*' -newer $WORK/start.stamp | grep . && echo "CRASH"
python - <<'PY'
import glob, nibabel as nb, pandas as pd
for b in glob.glob("/data/out/runs/sub-01_ses-1/sub-01/ses-1/func/*MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz"):
    c = b.split("_space-")[0] + "_desc-confounds_timeseries.tsv"
    img = nb.load(b); n = len(pd.read_csv(c, sep="\t"))
    assert img.shape[:3] == (91, 109, 91) and img.shape[3] == n, b
PY
```
- Collect finished visits into `derivatives/sub-X/ses-Y/` and `sourcedata/freesurfer/sub-X_ses-Y/`, moving the report last.

## Pitfalls
- `"run": [2]` (int) -> TypeError before start; use `["2"]`.
- Exit 0 or "finished successfully" is not proof; check crash files newer than the stamp and every file.
- Resume after a kill: remove `IsRunning*`, `gzip -t` every `mri/*.mgz`, delete 0-byte files in `surf/ label/ mri/transforms/`, cut `.stats`, partial `fsaverage`; scan non-`sourcedata` outputs for truncated `.h5/.gii/.json` (fMRIPrep >= 24 reuses them).
- Never run one visit twice at once; never move inputs while jobs are queued.
- Offline nodes: pre-fetch TemplateFlow, bind `TEMPLATEFLOW_HOME`.
- BBR fallback with shared scanner coordinates -> rerun the visit with `--bold2anat-init header`.

## XCP-D: canonical steps
```bash
apptainer run --cleanenv -B /data xcp_d.sif /data/fmriprep /data/xcpd participant \
  --participant-label 01 --mode linc --input-type fmriprep --file-format nifti \
  --nuisance-regressors 36P --fd-thresh 0.3 --min-time 240 \
  --lower-bpf 0.01 --upper-bpf 0.08 --despike --smoothing 0 \
  --motion-filter-type notch --band-stop-min 12 --band-stop-max 18 \
  --nthreads 8 --mem-gb 30 -w /tmp/xcpd_work --fs-license-file /data/license.txt
```
- `--mode` (linc, abcd, hbcd, nichart, none) sets defaults; with `none` every key option must be given. Check `--help` of the installed release: option names and defaults changed between versions.
- Models for `--nuisance-regressors`: e.g. 24P, 27P, 36P, acompcor, acompcor_gsr, aroma, aroma_gsr, gsr_only, none, or a custom YAML.
- `--fd-thresh 0` disables censoring; `--min-time` (s) drops runs with too little retained data.
- CIFTI: fMRIPrep with `--cifti-output 91k`, then `--file-format cifti`.

## More commands and options
```bash
apptainer run --cleanenv $IMG --version                       # record the exact release
# reuse a finished FreeSurfer subject instead of running recon-all again
... participant --participant-label 01 --fs-subjects-dir /data/freesurfer ...
# several subjects in one call (with or without the sub- prefix); fine for cross-sectional, one visit per call stays the rule
... participant --participant-label 01 02 03 ...
# small nodes: --nthreads 4 --mem-mb 8000 --low-mem  (slower, less RAM; more disk in the work dir)
# --clean-workdir only for one-shot runs: it deletes the cache that a resume would reuse
```
- `--ignore fieldmaps` switches SDC off for every run of the call; use it only as a recorded decision, not to save time.
- Resources per subject: >= 16 GB RAM, 10-30 GB of work-dir disk, roughly 2-8 h with FreeSurfer; run it as a
  Slurm job with the work dir on node-local or scratch storage.
- QC images live in `sub-*/figures/` next to the HTML report; open the SDC, BOLD-to-T1w and normalisation panels.
- Extra check: the preprocessed BOLD contains no NaN/Inf (`np.isfinite` on a nibabel load of each run).

## Lessons from UnifiedNeuroPrep runs
- File named T1w/BOLD holds something else (2D FLAIR, reformat, slab, phantom) -> inspect headers/images, leave it out before fMRIPrep averages it in.
- `IntendedFor` naming a JSON, DWI or another session's copy -> silently no SDC; link only same-visit BOLD.
- One `B0FieldIdentifier` across sessions -> one field map pooled from several days; one identifier per session.
- `IntendedFor` next to identifiers, or `bids::` URI without `B0FieldSource` -> silently no SDC; link one way.
- PEPOLAR pair with the same PE in both sidecars -> no SDC; never infer polarity from `dir-`.
- Degenerate field-map mask (more with age/atrophy) -> SDC 5-40 mm off with normal numbers; score SDC alignment per run, assessed per field-map method (PEPOLAR scores higher than GRE).
- Some visits of a subject without usable field map -> none of that subject's visits corrected (bias 0.17 of true change); site-wide no-SDC only by a person; SyN-SDC gave no gain.
- Longitudinal -> one fMRIPrep/FreeSurfer run per visit (per-subject run averages visits).

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `mri-preprocessing` skill.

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

The sMRI and resting fMRI routes of the UnifiedNeuroPrep repository run fMRIPrep once per visit with the defaults above, check completion and collect QC:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh doctor project.toml      # images, license, paths
./run.sh plan project.toml
./run.sh run project.toml --dry-run   # Slurm: nothing submitted
./run.sh run project.toml
./run.sh status project.toml      # at most every few minutes
./run.sh triage project.toml
./run.sh qc project.toml
```
