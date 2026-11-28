---
name: qc-review
description: Review the QC of a finished preprocessed neuroimaging dataset efficiently and record every decision - sMRI (fMRIPrep/FreeSurfer), fMRI, DWI (QSIPrep/QSIRecon), FLAIR/WMH (LST-AI) and EEG (MNE). Builds a review worksheet from the automatic QC flags (FAIL plus picture-type CHECK flags only; motion, tSNR and eTIV stay threshold counts), finds dataset-wide misfiring rules from the numbers, judges outliers by numbers first (alignment score, Dice, Jacobian, field-map edge score) and views only a few dozen figures per dataset, writes verdict + note + whether the picture was viewed, checks delivered ROI time series and connectivity arrays for NaN/Inf/time-point errors, makes sure every left-out visit or run has a reason, and drafts decisions for the researcher. Use after automatic QC, before packaging or delivery, or when asked to review, triage or summarize QC flags. Works with any pipeline's QC numbers. Processing and reruns are the mri-preprocessing skill; tables and packages are mri-data-organization.
---

# QC review: numbers first, few pictures, every decision recorded

Automatic QC flags; this skill turns the flags into a short, traceable review. The agent drafts verdicts; a
researcher decides accept / rerun / exclude. Nothing is deleted from the outputs or the package: problems are
recorded, the analysis decides what to leave out.

Files in this skill:
- `references/flag_guide.md`: what each flag usually means per modality, dataset-wide patterns, verdict patterns,
  when and how to recalibrate thresholds. Name the row you follow, or write "no earlier case".
- `references/worksheet_format.md`: folder layout, the QC summary JSON the worksheet script reads (any pipeline can
  write it), worksheet columns, decision records.
- `references/lessons-index.md` + `references/lessons.md`: the shared lesson rows; open the index, pick the topic
  (QC review, flags, exclusion; the tool at hand) and read only the listed lines of `references/lessons.md` before
  recommending a rerun or exclusion.

## Before you start

Ask only for what cannot be detected: where the outputs (and their QC) are. Then confirm the QC describes the current
version of the data: no jobs of the study still queued or running, and the automatic QC recomputed after the last
rerun (a stale summary reviews old outputs).
Images stay local: open figures only with your own local image tool, and only the ones the user agreed to (show the
proposed paths first). Before sending any image to an API model, tell the user it may cost many tokens and needs
their explicit selection; never send images automatically.

## What you read

| Evidence | Holds |
| --- | --- |
| QC summary (`<output>/qc_summary.json`, format in `references/worksheet_format.md`) | per modality: every flag as one text line, processed units, figure paths, automatic QC numbers |
| per-unit QC JSON and figures (`<output>/<modality>/qc/auto/`) | mask overlays, motion plots, SDC review images, metrics per visit / run |
| `<output>/<modality>/left_out.tsv` | every visit not processed, with category, status and reason |
| pre-flight findings | raw-input problems found before processing |
| native tool reports (fMRIPrep / QSIPrep HTML, EEG `qc_figures/`) | for flags no figure or number settles |
| decision records (append-only) | researcher decisions and explicitly requested AI observations |
| processing log | what ran, left-out reasons, step notes |

## Workflow

1. **Build the worksheet.** `python3 scripts/qc_review_list.py build <output>/qc_summary.json [--modality fmri]
   [--cap 40]` writes `<output>/<modality>/qc/review_worksheet.tsv` per modality and prints flag counts per rule with
   their share of the dataset. Each flag gets a severity (FAIL / CHECK), a kind (validity / picture / threshold /
   unknown) and a queue (picture / numbers / shared-cause / threshold / resolved). Classify every `unknown` row by
   reading it. A rebuild keeps everything already filled in. Without a QC summary, write the minimal JSON from your
   own flags (`references/worksheet_format.md`) or fill the same columns in a spreadsheet.
2. **Dataset-wide rules first.** A rule flagging most units (`shared-cause`, or > 10 % of the dataset) is almost
   always a misfiring rule or input table, not bad data. Look at the distribution of the underlying number, a few
   example figures (kept in the picture queue) and the "Dataset-wide flags" table of the flag guide; fix the rule or
   input, recompute the QC, build again. Never view every figure of such a rule.
3. **The review list is FAIL + picture-type CHECK only.** Registration / alignment, BOLD-T1w and brain-mask Dice,
   template Dice / correlation / Jacobian, mask volume ratio, topology, GM/WM or intensity outliers, field-map /
   SDC outliers, WMH segmentation, EEG artifact components. Threshold-type CHECKs (motion, tSNR, eTIV, short data,
   no-signal regions) are summarized by counts; a picture adds nothing, the researcher sets the threshold.
4. **Numbers before pictures.** Judge each row from its numbers first (table below); a row whose numbers sit inside
   the dataset's normal range is `ok` with `[picture not viewed] ok by numbers (...)`. View figures only for
   numeric outliers and FAILs the numbers do not explain, plus a few typical units for comparison. **Picture budget:
   a few dozen figures per dataset at most** (`--cap`, default 40 per modality); rows beyond it are in the `numbers`
   queue.
5. **Motion in a large dataset.** View a stratified sample of about 20 motion-only CHECKs (by mean FD < 0.4,
   0.4-0.6, 0.6-0.9, > 0.9 mm and max FD < 3, 3-10, > 10 mm). If anatomy and alignment are fine in the sample, view
   no more motion pictures; list from the numbers only corrupt frames (max FD > 50 mm) and sustained high motion
   (mean FD > 0.8 mm and > 50 % of frames above 0.5 mm). If the sample shows processing errors at high motion,
   review every motion CHECK above the level where they start. Compare motion only within one TR (short-TR runs show
   respiration pseudo-motion).
6. **Record every reviewed row** in the worksheet: `verdict` (`ok` | `check` = a researcher must look | `fail` =
   processing is wrong), `note` starting with `[picture reviewed]` or `[picture not viewed]`, one concrete line
   (what the flag was, what the numbers / picture show, e.g. "template mask 980 mL vs FreeSurfer 1600 mL"),
   `evidence` (paths relative to the output, under `<modality>/`, ";"-separated: every figure you viewed), and
   `suggested_decision` (accept / rerun / exclude, or empty to leave it open). Then
   `python3 scripts/qc_review_list.py check <worksheets> [--cap 40]`: it reports missing verdicts and notes, evidence
   outside the modality, more viewed pictures than the budget, and left-out visits without a reason.
7. **The researcher decides.** Show the FAIL list, every `check` / `fail` verdict and the drafted decisions; the
   researcher records (or edits) them. Never record a decision on the user's behalf. Use the visit label
   (`sub-X_ses-Y`) for visit decisions and the run label (`sub-X_ses-Y_task-rest_run-2`) for run decisions: a run
   decision stays a run-level record and must never be recorded on the visit label (that would cover every run of
   the visit). An `exclude` on a visit lists it in `left_out.tsv` with the note; a researcher note on an already
   listed visit replaces the automatic reason.
8. **Every left-out unit has a reason.** `left_out.tsv` covers visits that were not processed (no T1w, other tasks
   only, pre-flight ERROR, researcher exclusion, failed or not run). Units left out before processing (scans dropped
   from a BIDS view on purpose, runs excluded by the pre-flight, known source defects) need a researcher note too:
   record them as decisions on the run or visit label and list them in the processing report. After a rerun,
   rebuild the worksheet: fixed flags turn `resolved` and stay in the file.
9. **Arrays.** `python3 scripts/check_arrays.py <output>/fmri/connectivity [<output>/dwi/connectivity] --report
   <output>/fmri/qc/array_check.tsv` (exit 1 on FAIL). NaN is allowed only as a whole region without signal or
   coverage (an all-NaN time-series column, matching NaN rows and columns of the matrix). Partial NaN, any Inf, every
   region NaN, labels that differ, time points different from the run's volumes minus non-steady-state, or FC NaN
   regions that differ from the time series are FAIL: rerun that run's FC step. Square time series (as many volumes
   as ROIs) are ambiguous in orientation: never infer the axis from the shape.
10. **Report.** In the dataset's processing report, under "what you still have to check": the FAIL list, every
   `check` / `fail` verdict with its note, threshold CHECKs by counts only (runs with mean FD > 0.5 / > 0.9 mm), the
   number of pictures viewed, and which conclusions came from pictures and which from numbers.

## Numbers to judge before any picture

| Modality | Numbers | Outlier first, then picture |
| --- | --- | --- |
| sMRI | FreeSurfer vs fMRIPrep `brain_mask_dice`, `brain_mask_volume_ratio`; MNI `jacobian_max`, `jacobian_extreme_percent` | Dice < 0.88, ratio outside 0.85-1.15, Jacobian max > 15 or nonpositive |
| fMRI | alignment score `bold_t1_edge_correlation` (edge correlation of the template-space BOLD reference with the template-space T1w), `bold_t1_mask_dice` with `bold_t1_brain_coverage` and `bold_t1_mask_size_ratio` (`oversized_bold_mask`), SDC `edge_score` (with `reference`, `reference_median` and robust z; reference = the runs with the same field-map method when there are at least 50, else the study), `t1_median_over_p999` and `t1_dark_fraction` (failed T1w bias correction), `tsnr_median` with `mean_fd_mm` (tSNR > 200 and FD < 0.05 mm = possible phantom) | robust z below -3 and below 0.8 x the study median for the alignment score; SDC rules in the flag guide |
| DWI | `t1_dice_distance`, `mean_fd`, `max_fd`, raw bad slices and dropout after correction, MRtrix ACT / SIFT2 counts | Dice distance > 0.2 = FAIL, > 0.1 or a dataset outlier = picture |
| FLAIR | `lesion_volume_ml`, `empty_mask`, regional coverage, `t1_mni_brain_dice`, `t1_mni_jacobian_extreme_percent` | robust z > 3.5 (registration), WMH volume \|z\| > 3, > 5 % WMH outside the atlas |
| EEG | `bad_channel_ratio`, `ic_removed_ratio`, `retained_ratio`, `ec_eo_alpha_ratio`, `roi_log10_sd` | flags in the flag guide; spectra and component figures for the picture-type ones |

Checked by hand when a flag points there (not part of the usual automatic QC): Euler number and largest topology
defect (`recon-all.log`, `mris_euler_number`), GM/WM contrast-to-noise, the BBR registration fallback and its cost
(native fMRIPrep report / log), aCompCor mask overlap. Outlier rules for number flags: dataset robust z beyond 3.5
AND beyond an anatomical floor; recalibrate as described at the end of the flag guide.

## Per-modality notes

- **sMRI / fMRI.** The mask overlay shows the brain mask on the T1w; the motion figure FD and DVARS per run; SDC
  review images show the field-map reference with the registered BOLD edges. Judge layer by layer (anatomy, template
  fit, BOLD alignment, time series) and name the failed layer in the note. A failed T1w bias correction affects only
  the preprocessed T1w: FreeSurfer and FC stay usable, say so. Registration fallback whose white-matter border does
  not follow the EPI -> rerun that visit with `--bold2anat-init header` (mri-preprocessing skill). One bad run never
  drops the visit's other runs.
- **DWI.** The b0 reference with the T1w brain outline shows registration and field of view at a glance. QSIPrep
  processes a subject's visits together, so a left-out visit can leave out the subject; `left_out.tsv` says so.
  Nodes outside the DWI field of view are NaN rows/columns by design.
- **FLAIR / WMH.** Review the WMH overlay for every FAIL and segmentation CHECK: missed lesions, leakage into cortex or
  artefacts, registration. The BIANCA-removed share is information, not a rule.
- **EEG.** Judge picture-type flags from the recording's spectra, channel and component plots and the artifact record
  (bad channels, removed components). SKIPPED conditions (below the minimum duration) are rule-based, not failures;
  record the duration.

## Scripts (`scripts/`)

| Script | Purpose | Needs |
| --- | --- | --- |
| `qc_review_list.py build` | review worksheet per modality from the QC summary JSON: severity, kind, queue, picture budget, flag counts | stdlib |
| `qc_review_list.py check` | worksheet complete, notes prefixed, evidence valid, budget kept, left-out reasons present | stdlib |
| `check_arrays.py` | NaN / Inf / shape / time-point check of ROI time series, FC and SC (CSV, `.npy`, `.mat`) | stdlib for CSV; numpy (+ scipy, h5py for v7.3) for `.npy` / `.mat` |

## Optional: with the UnifiedNeuroPrep CLI

The CLI writes everything this skill reads: `./run.sh qc project.toml` collects `<output>/qc_summary.json`
(`routes[].review_items`, `review_flag_counts`, `automatic_qc` (fMRI runs with `sdc_applied`, `sdc_sources` and
`sdc_ok`), `anatomical_qc`, `sdc_alignment_qc`, `sdc_coverage` (visits without SDC by reason), `sdc_plan` (fMRI / DWI: sites, per-site notes, visits without SDC by decision), `numeric_outlier_qc`, `native_image_qc`, `regional_qc`, `wmh_group_qc`, `eeg_quality`, `left_out`,
`latest_decisions`), per-unit figures under `<output>/<modality>/qc/auto/` (`*_smri_mask_overlay.svg`,
`*_motion.svg`, `*_dwi_mask.svg`, `wmh_overlay.svg`), `<output>/<modality>/preflight.tsv`, `left_out.tsv`, native
reports under `<output>/<modality>/derivatives/`, decisions in `<output>/qc_reviews.json` and the log
`<output>/logs/processing_log.md`.

```bash
./run.sh status project.toml                            # nothing of the project queued or running
./run.sh qc project.toml                                # fresh qc_summary.json after the last rerun
python3 scripts/qc_review_list.py build <output>/qc_summary.json
python3 scripts/qc_review_list.py check <output>/*/qc/review_worksheet.tsv --commands project.toml   # + draft review commands
./run.sh review project.toml --modality fmri --target sub-01_ses-1_task-rest_run-2 --decision exclude \
  --note "[picture reviewed] BOLD reference off the brain" --evidence fmri/qc/auto/sub-01_ses-1/<figure>
```
`--commands` prints draft `./run.sh review` commands for rows with a suggested decision; the researcher runs (or
edits) them. `./run.sh review` appends to `qc_reviews.json` and rewrites `qc_summary.json` and
`<modality>/left_out.tsv`. Never run `review` on the user's behalf and never confirm the project assistant's
proposals (`./run.sh ask`, the workbench) for them. Targets longer than 80 characters are recorded by hand with a
shorter unique run label.
