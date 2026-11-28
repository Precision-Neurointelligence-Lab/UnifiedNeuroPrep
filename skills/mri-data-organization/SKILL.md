---
name: mri-data-organization
description: Organize preprocessed MRI results (FreeSurfer T1 and tables, per-run atlas ROI time series and FC, QC) plus phenotypes into analysis-ready, verifiable subject/visit tables and checksummed packages (plain Python / pandas / nibabel; the optional UnifiedNeuroPrep CLI automates inventory and packaging). Use after preprocessing, or when a collaborator or data release delivers derivatives - for dataset overviews (subjects, visits, longitudinal vs cross-sectional counts), identity and visit verification, persistent subject/sample indices, long/cross split per modality, age at scan and diagnosis at scan, per-run fMRI metadata (TR, volumes, mean FD), records of every left-out session or run, checks of ROI data someone else processed (atlas, ROI order, denoising fingerprint, software version), and package completeness checks. Preprocessing itself is the mri-preprocessing skill; downloads and uploads are the data-transfer skill.
---

# MRI data organization: from derivatives to verifiable subject/visit tables

This skill never reruns preprocessing. When a result is missing, record it as missing and point to the
mri-preprocessing skill; when data must be fetched, use the data-transfer skill (after the user agrees). Scope: T1
anatomy, resting fMRI ROI/FC, FreeSurfer tables and the phenotypes needed to use them; the same ID, index and
completeness rules apply to DWI, FLAIR and EEG packages. Files in this skill:
- `references/organization_rules.md`: the full rules, one section per step (checklist for a new dataset).
- `references/third_party_data.md`: checks of data you did not process (labels, denoising fingerprint, ROI order,
  software version, anatomy from elsewhere).
- `references/lessons-index.md` + `references/lessons.md`: the shared lesson rows for inputs, phenotypes, IDs,
  packaging and delivery; open the index, pick the topic and read only the listed lines of `references/lessons.md`.

## Before you start: ask the user

Ask ONLY for what cannot be detected, once, and write it into the study's config or notes so later runs do not ask:
1. **Input folder**: the BIDS root (a DICOM folder is converted to a new BIDS folder first), plus any folder of
   delivered derivatives or phenotype files outside the BIDS tree.
2. **Output folder**: outside the input tree; organized tables and packages go there.
3. **FreeSurfer license**, only if missing results must be produced (sMRI / fMRI / DWI / FLAIR regional).
4. **Container image paths**, only if this machine cannot pull images.
Detect, do not ask: sessions, modalities and visit structure (the inventory below), phenotype files
(`participants.tsv`, `phenotype/`, `*_sessions.tsv`, `*_scans.tsv`), the fMRI task label (ask only if several
rest-like labels exist), container runtime, CPU/memory, Slurm. Decisions that change identity, time points or image
choice (below) are asked as one options question when they come up; everything else proceeds.

## Ground rules

- Source files are read only; copies are verified (size, checksum, or content + affine for converted images).
- Inspect a representative case first (shapes, axis order, labels, ID fields), then confirm the rest follows it.
  Never infer an ROI count from file size or names, never infer identity from folder names alone.
- Reruns must not change existing indices, must not copy again, and must never overwrite files whose content differs
  (report them as conflicts). A rebuilt table or package may only ADD rows, columns and files unless a removal is
  intended and listed with a reason.
- Missing values are explicit (`NA`); never create empty placeholder images or fabricated rows. When reading tables
  that contain the literal string "NA", disable automatic NA parsing (pandas `keep_default_na=False`).
- Show the user both the label-based numbers (step 0) and the final numbers after verification, and explain the
  difference.

## Workflow

1. **Overview first** (seconds, names only):
   ```bash
   python3 <skill>/scripts/dataset_overview.py --name <study> \
     --source "T1=glob:<bids>/sub-*/ses-*/anat/*_T1w.nii.gz" \
     --source "fMRI=glob:<bids>/sub-*/ses-*/func/*_task-rest*_bold.nii.gz" --out <work dir>/overview.md
   ```
   Sources may also be `.mat` label cells, table columns or lists (script header). It prints per modality and for the
   union: subjects, time points, longitudinal (>= 2 time points) vs cross-sectional subjects and time points, time
   points per subject, time points with both / only one modality.
2. **Inventory**: one row per subject and session of the raw BIDS tree -> `<output>/metadata/sessions.csv`
   (participant_id, session_id, cross, long, visit_order, visit_count, available modalities, sex, diagnosis, age).
   Subject-level sex and diagnosis carry across visits; a baseline age is not copied to later visits unless a
   visit-specific age exists. Its cross/long describe the RAW visit structure; analysis tables count PROCESSED time
   points per modality (below).
3. **Identity and time points**: verify before anything is joined (rules below and in the references).
4. **Phenotypes**: copy every delivered phenotype / demographic / visit / scan-date file unchanged; build one
   standardized table (participant_id, session_id, sex, age at scan, diagnosis at scan, days from baseline + source
   columns) and join it to the inventory and the packages so they carry per-visit values. Check afterwards that sex
   and age are not all `NA`.
5. **Per-run metadata**: for every fMRI run keep run_id, volumes, dropped non-steady-state volumes, time points used,
   TR (from the sidecar), mean FD, confounds used, software version, source file.
6. **Package** per modality: one archive (`<output>/packages/<modality>/<study>_<modality>.tar`) with the
   derivatives, the index, the source phenotype files (unchanged), QC records, `left_out.tsv` and a provenance record
   (settings, software and image versions, atlas checksums); a manifest with size + SHA-256 of every member, written
   while packing and re-checked after writing (`sha256sum -c`, or a small standard-library verify script shipped
   inside the archive so a collaborator can check it). Nothing is uploaded here (data-transfer skill). Then run the
   completeness checklist.
7. **Report**: counts (subjects, time points, long/cross per modality), missing modalities, T1 export, atlases,
   features, every left-out item with its reason, unresolved items, open decisions. Keep a data-completeness note per
   dataset: missing sex / age / interval, age-interval mismatches, age precision, imaging gaps, as counts and shares of
   all subjects and of the modeling population (e.g. subjects with >= 2 fMRI time points).

## IDs and indices (one rule for every file and modality)

- `subject_id` = `sub-<label>`, `session_id` = `sub-<label>_ses-<label>`, `run_id` = the raw BIDS image name
  (`sub-X_ses-Y_task-rest_run-01_bold`), plus `task` and its type (rest / task) per run. No other ID columns (`sub`,
  `ses`, `session`, `time_id`, ...) in delivered tables; keep the source's own IDs as `source_subject_id` and fields
  whose meaning differs from a standard name with an `original_` prefix.
- Keep official IDs exactly (leading zeros). The session label is the dataset's official visit label as is; a
  dataset without session labels gets one label for all (e.g. `baseline` or `ses-01`), stated in the docs.
  A phenotype table that spells a label differently (`ses-1` vs `ses-001`) joins no visit: the index build warns
  (`metadata/sessions.csv`); fix the table's labels, never give one visit a second label.
- Integer indices `subject_idx` / `sample_idx` (0-based) are assigned ONCE for the whole dataset (not per modality, not
  per long/cross), persisted, reused on every rerun; new records are appended and never renumber old ones. Back up the
  index tables outside purged scratch space: they are the one thing a rerun cannot rebuild identically.
- A row number is a position in one file (state the file, base 0/1 and header); never assume it equals an index.
  `subject_id` + `session_id` must identify exactly one imaging time point.
- Across datasets, identity = dataset name + subject_id; global indices, if needed, follow the same append-only rule.

## Long / cross per modality

Count PROCESSED time points of each modality separately (`rest` = fMRI with its anatomy, `dwi`, `flair`, `eeg`):
>= 2 = long, 1 = cross. Adding a modality never changes another modality's long/cross. Several runs in one session do
not make a subject longitudinal. Report conflicts with a source's own long/cross definition instead of overwriting it.

## Age and diagnosis at scan

- Age at scan = the most precise baseline age available (months or decimals; else the earliest visit's whole years)
  + days since baseline / 365.25, so within-person age differences equal the intervals. Never use whole-year ages per
  visit (in one dataset 13 % of visit pairs were off by about a year). Keep the delivered per-visit age as a
  supplementary column and record delivered ages that rounding cannot explain.
- Age coded in bins or truncated for privacy stays a category or lower bound, never a precise number.
- Diagnosis at the scan, not baseline or final. Use an official visit-level diagnosis when it maps to the imaging
  visit; otherwise match the nearest clinical visit only after showing the user the gap distribution and agreeing on
  a window (e.g. +-365 days); outside it `NA`. A remitted diagnosis stays its own category (`<group> (past)`).
- Duplicated visit rows (e.g. two baseline codes for one visit): choose by date and record it.

## Identity and time-point checks

Folder names in a BIDS tree built by someone else are not proof of identity: in one dataset 36 % of the FreeSurfer
inputs belonged to another subject (later-numbered subjects' files placed in earlier subjects' folders, several
official sessions merged into one visit folder). Two independent checks, never one alone:
1. **Metadata**: with an official per-scan table, match JSON acquisition fields (AcquisitionTime to 0.1 s,
   SeriesDescription, SAR, TxRefAmp, ShimSetting, DeviceSerialNumber, TE / TR / flip / TI, slice thickness,
   orientation) against ALL official records; require a unique match with >= 4 agreeing fields. Without per-scan
   metadata: the acquisition date must be the labelled subject's nearest official visit.
2. **Content**: FreeSurfer volumes vs the official volume table, bias-corrected per FreeSurfer version, median |log
   ratio|: same person ~0.023-0.026, another person ~0.14-0.15, cut 0.06. A best-match search over all official rows
   does NOT identify people (a few volumes match some stranger at ~0.01): use content only to confirm or flag the
   labelled identity.
Outcomes: metadata + content agree -> keep (a verified misfile goes back to the true subject, provenance keeps the
folder); date passes, content fails -> keep with a content flag; no date -> content decides; neither -> keep the label
as `identity_unverified`; a date pointing to another visit of the same subject -> unresolved with candidates.
Byte-identical "later visits" and conflicting folder vs file-name entities are stopped and reported.

## T1 and fMRI content

- T1 = FreeSurfer `brain.mgz` converted to NIfTI (`T1.nii.gz` or `<tag>_desc-brain_T1w.nii.gz`), voxels and affine
  verified; other candidates (`norm.mgz`, `desc-preproc_T1w`, a longitudinal template) only after asking.
- fMRI: confirm atlas, label order, time x ROI axis and identity per run. Keep every atlas and every run; runs are not
  merged unless the researcher decides a rule (then the merge script of the mri-preprocessing skill). The 135-ROI atlas
  (Schaefer100 + 35 subcortical) contains Schaefer100 as its first 100 columns; 35-only or 100-only data are named as
  what they are. Data in other spaces are reported, not used.
- MRI feature tables: only existing MRI-derived tables; raw copies kept; standardized tables per feature set with
  `feature_level` subject / timepoint / run; never mix processing versions (e.g. FreeSurfer 5.3 / 6 / 7) in one table;
  unmatched rows go to an unresolved table, not dropped.

## Completeness of a delivered package (check every time)

| Kind | Required |
| --- | --- |
| Phenotypes | every delivered phenotype / demographic / visit file exactly as delivered, or a written reason why there is none; plus the organized index (IDs, per-modality long/cross, per-visit demographics, file locations) |
| fMRI | per-atlas FC and ROI series for every atlas, one entry per run; run table (TR, volumes, mean FD); per-run QC; list of no-signal ROIs by run (header only when none); denoising settings; ROI label tables; confounds |
| Anatomy | FreeSurfer outputs and stats tables, completion status per session |
| Left-out items | one record per session or run that is in the raw data but not in the package: reason (missing T1w, pre-flight error, intentional exclusion, failed after retry, QC decision), evidence, who decided |
| QC | automatic QC, researcher decisions (`qc_reviews.json`), known issues |
| Docs | source, processing, software versions, differences from earlier versions |
Not allowed: organized tables outside the index, intermediate pieces (per-chunk QC parts, logs, work files), merged
runs unless asked. Before replacing an earlier package, compare member lists and the index: nothing previously
delivered may disappear without a listed reason. Every path listed in an index must exist in the package.

## Scripts (`scripts/`)

| Script | Purpose | Needs |
| --- | --- | --- |
| `dataset_overview.py` | step 0 label-based counts per modality and union (long/cross, overlap) | pandas (+ scipy/h5py for .mat) |
| `check_roi_order.py` | ROI column order of delivered FC vs your own reference FC; spectral low-pass check | numpy, pandas, scipy |

## Optional: with the UnifiedNeuroPrep CLI

```bash
./run.sh dicom scan|probe|convert|classify|assemble ...  # DICOM -> review mapping.tsv -> a NEW BIDS folder
./run.sh inventory project.toml      # <output>/metadata/sessions.csv (cross/long = raw visit structure, phenotype join)
./run.sh package project.toml        # <output>/packages/<modality>/<project>_<modality>.tar + manifest; nothing uploaded
./run.sh verify <package folder, .tar or packages/>     # checksums.json + verify.py also work without the CLI
./run.sh methods <package>           # METHODS.md draft from the package records
```
Set the standardized phenotype table as `[phenotype].file` with `[phenotype.columns]` (participant_id, session_id,
sex, diagnosis, age) in `project.toml` so inventory and packages carry per-visit values. Packages hold the per-route
derivatives, `left_out.tsv`, `preflight.tsv`, the source phenotype files under `metadata/phenotype/`, QC records
(`qc_reviews.json`), `<output>/provenance.json` with a reproducibility level, `checksums.json`, `verify.py` (Python
3.8+, standard library; exit 0 = match, 1 = mismatch, 2 = incomplete) and `METHODS.md`. `--shareable` rewrites paths,
user and host names in text members for packages that leave the group (imaging data and source phenotype files are
copied unchanged).
