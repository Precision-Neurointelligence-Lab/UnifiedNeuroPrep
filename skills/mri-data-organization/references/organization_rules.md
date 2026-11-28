# Organization rules (full version)

The condensed rules are in `SKILL.md`; this file explains each one. Use it as the checklist for a new dataset.

## 1. Scope and principles

Organize the raw demographic / clinical information, a standardized phenotype table, the FreeSurfer-processed T1,
existing fMRI ROI data and existing MRI-derived feature tables. Non-MRI omics, PET- or CT-derived tables are not
organized (say so in the report). Copy into the output and keep the sources; apart from the T1 format conversion,
nothing is reprocessed and no features are recomputed. Inspect the actual data instead of assuming a layout. Proceed
with everything that can be done reliably; list real ambiguities about identity, time points or image choice with
candidates and a recommendation, ask about those items, and continue with the rest meanwhile.

## 2. Representative case first

Pick one well-documented subject / time point. Check how the source subject ID, the imaging session label and the
clinical visit ID relate; where the T1 is and what processing it is; read the fMRI content (shape, labels, which axis
is time, which is ROI; 35, 100 or 135 regions; time series, connectivity matrix, voxel image or atlas label map); the
fields and level of every feature table. Then confirm that the other files follow the same structure. Count the data
and check free space before bulk copies.

## 3. IDs and integer indices

`subject_id` (official, leading zeros kept), `subject_idx` (0-based, one per subject, shared by all visits),
session / time-point label (unique within a subject; not a clinical visit ID unless verified), `sample_idx` (0-based,
one per subject + time point). Runs and acquisitions keep `run_id` and never count as time points. Indices are
assigned for the whole dataset at once, persisted and reused; new records never change existing numbers. Across
datasets combine with the dataset name.

## 4. ID vs index vs row number

Check what every source `id`, `idx`, `subject`, `session`, `visit` field really denotes (subject, imaging time point,
clinical visit, run, array position or table row); never decide by the field name alone and never reuse a source idx
as `subject_idx`. A row index belongs to one file (state file, base, header). Keep the original fields and values;
document the mapping. Deliver: subject index, sample index, ID mapping (source -> standard) and an index dictionary
(meaning, uniqueness scope, numbering, ambiguities of every field).

## 5. Raw and standardized phenotypes

Copy demographic, clinical, visit, scan-record, ID-mapping, data-dictionary and code-book files unchanged (keep names,
formats, relative folders). The standardized table has one row per imaging time point: subject_id, subject_idx,
session, sample_idx, per-modality long/cross, sex, age at scan, diagnosis at scan, data location. Age and diagnosis
refer to the scan (rules in `SKILL.md`). Prefer official imaging-to-clinical links; when an age must be computed, record
source fields and method; nearest-visit matching only after reporting the gap distribution and agreeing on a window.
Without reliable evidence: `NA`; never force diagnoses into a few groups. Sources, code mappings and matching methods
go into a provenance table so the main table stays compact and traceable. Extra clinical scores may go into a
supplementary table.

Fetch phenotype files with every download (`participants.tsv/json` at any depth, `phenotype/`, `*_sessions.tsv`,
`*_scans.tsv`, top-level README / extra CSVs) and look for demographics outside the BIDS tree (project pages, a
separate behavioural folder, harmonized-phenotype projects that publish per-study tables). In the download report,
say per dataset where age, sex and group live, whether age is per session or only at baseline, whether it is binned,
and what needs a separate application. A longitudinal dataset without obtainable per-session age (or interval) cannot
be used for trajectories: report it before processing.

## 6. Long / cross and folder layout

Long = >= 2 confirmed imaging time points of the modality, cross = 1; one subject belongs to one group per modality.
Runs, sequences and repeated processing versions do not add time points. Missing modalities are kept as missing, not
required. If a tree by group is wanted: `long/<subject_id>/<session>/` and `cross/<subject_id>/` with the real session
and `sample_idx` kept in every table; folder names use IDs, not integer indices.

## 7. T1 choice and conversion

One target T1 per time point. Prefer an existing FreeSurfer-processed T1; if only `.mgz` exists, really convert it
(never rename the extension). Identify what each candidate is (`T1.mgz`, `norm.mgz`, `brain.mgz`, ...) and use one rule
for all; ask when unsure (the usual choice: `brain.mgz`). Never use a subject-level longitudinal template as a visit T1.
No registration, resampling, cropping or normalisation; verify dimensions, voxel size, orientation / affine and data
values; record source, type, method and target. Several results for one time point get explicit acq/run suffixes.

## 8. fMRI ROI data

Prefer complete 135-ROI data (Schaefer100 cortex + 35 subcortical): the first 100 columns are Schaefer100, so one
file serves both. Confirm atlas, labels and order from the content, not from the file name or the number 135. Read
shapes and axis meaning; time series: time vs ROI axis; matrices: the order of both axes. 35-only data are named as
such; separately stored 100 and 35 data are combined only when subject, time point, run, time axis, processing
version and label order agree. Voxel-only fMRI or atlas label maps are recorded as "no ROI derivative yet". Keep the
delivered format and label documentation. Centrally stored multi-subject files stay as they are, with an index that
locates every record (file, variable, cell, base).
When preprocessed BOLD (atlas space, 2 mm, with confounds) exists, all atlases can be extracted with the same method
(mri-preprocessing skill); when only ROI tables exist, subcortical signals cannot be derived from cortical tables:
report it, do not download raw data or start preprocessing without the user's decision.

## 9-10. MRI feature tables at the right level

Copy the raw feature tables completely (names, ID fields, feature columns, units, atlas, method, version notes).
Standardized tables carry subject_id, subject_idx, session, sample_idx, feature_level (subject / timepoint / run /
unknown), run_id, source_file, source_record, match_status, notes and the features. Different methods, atlases,
versions or levels are separate tables. Subject-level features join by subject only (no fake per-visit copies);
time-point features need subject + session; run-level features keep run_id; a missing time field does not make a
feature subject level (mark unknown). Matrices are located by file + key + row / slice, never by assuming the matrix
order equals the phenotype table order.

## 11. Unmatched, duplicate and ambiguous records

Record source file, original record, field and value, reason, evidence, candidates, status and what is still needed.
Never guess identity or time point from similar ages, final diagnosis, file order or similar names; never silently
choose among duplicates. Unmatched features go to an unresolved table, not into the matched data. Scans of different
modalities on different dates are not merged into one time point without evidence.

## 12. Indexes and manifest

Long and cross index tables (IDs, data location, T1 and fMRI paths, availability, internal locators for central
files), a run-level index for several runs per session (the phenotype table stays one row per time point), and a file
manifest (source path, target path, subject, session, modality / feature type, processing or conversion status). State
whether internal indices are 0- or 1-based.

## 13. Final verification

Re-runnable scripts that keep IDs, do not copy twice and never overwrite differing files. Verify: subject_id <->
subject_idx and subject + session <-> sample_idx are one-to-one; identities and time points agree across phenotype,
long/cross, images, fMRI and features; every index entry locates a file or record; raw tables are complete and the
standardized ones traceable; T1 conversions are exact; fMRI dimensions and labels match the records; missing,
duplicate, multi-run and unmatched cases are recorded. Spot-check one long and one cross case end to end (phenotype ->
image folder -> features -> raw table). Finish with an organization report. If the source cannot be reached from this
environment, say so and provide a check script for the machine that can; never claim checks that did not run.

## 14. Communication

Collect the questions that need the user (T1 candidate, storage location, diagnosis window, returning a misfiled scan
to its true subject, whether to start preprocessing for missing results) into one options question; do not stop for
anything else. Report major findings at once (identity mix-ups, no space, missing data). End with a self-contained
summary: what was done, the numbers, what is unresolved.

## Storage and backups

Large derived files live in the study's output or scratch space; code, logs and the persistent index tables also need
a copy that is not purged. Never touch files only to avoid a purge policy; data that must be kept long term go to
backed-up storage. Moving a tree between file systems: `rsync -a`, then `rsync -a --checksum --dry-run` must list
nothing, then delete the old copy (in a job on a shared cluster).
