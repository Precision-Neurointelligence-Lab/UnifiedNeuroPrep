# Review worksheet and QC summary formats

## Folder layout the scripts expect

```
<output>/
  qc_summary.json                       # input of qc_review_list.py build (format below)
  <modality>/                           # smri, fmri, dwi, flair, eeg (any name works)
    qc/review_worksheet.tsv             # written by build, filled by the reviewer
    qc/auto/...                         # figures and per-unit QC JSON (evidence must lie under <modality>/)
    left_out.tsv                        # every unit not processed: participant_id, session_id, ..., reason
```
Evidence paths in the worksheet are relative to `<output>` and must start with `<modality>/`.

## QC summary JSON (minimal form for `build`)

Any pipeline can write this; the UnifiedNeuroPrep CLI writes a richer version with the same keys.
```json
{"output": "/abs/path/to/output",
 "routes": [
   {"modality": "fmri",
    "run_records": [{"participant": "sub-01_ses-1"}, {"participant": "sub-02_ses-1"}],
    "review_items": [
      "fMRI run sub-01_ses-1_task-rest_run-1: low BOLD/T1w edge correlation (0.05), mean FD 0.62 mm",
      "sMRI sub-02_ses-1: brain-mask Dice 0.81",
      "FAIL sub-02_ses-1: native fMRIPrep report missing"],
    "qc_figure": "/abs/path/to/output/fmri/qc/auto/sub-01_ses-1/sub-01_ses-1_motion.svg"}]}
```
- `run_records[].participant`: one entry per processed unit (visit), used for the share of the dataset a rule flags.
  EEG may give `eeg_quality[]` items with `recording` + `condition` instead.
- `review_items`: one text line per flagged unit. Recognised forms: `fMRI run|sMRI|DWI|MRtrix <label>: flag, flag`,
  `EEG FAIL|CHECK: <label> (flag, flag)`, `WMH FAIL|CHECK: <label>: flag, flag`; any other line is one flag, with
  `FAIL` / `CHECK` taken from its text. The unit label is the longest BIDS-like label (`sub-X_ses-Y_task-rest_run-2`).
- Any key ending in `figure` anywhere in the route (string value) is a candidate figure; the figure whose name holds
  the unit label is attached to its row.
- Flags are classified by wording (first match wins): validity (missing, unreadable, failed, counts differ, TR
  differ, no SDC, nonpositive, ...), threshold (FD, motion, tSNR, eTIV, no-signal, dropout slices, short data),
  picture (registration, Dice, Jacobian, mask ratio, topology, Euler, SDC / field map, edge correlation, alignment,
  intensity, coverage, WMH, segmentation, EEG artifact flags), else unknown.

## Worksheet columns (`review_worksheet.tsv`, tab-separated)

| Column | Filled by | Meaning |
| --- | --- | --- |
| modality, target, visit | build | unit label (run or visit) and its visit |
| severity | build | FAIL (explicit, or a validity flag) or CHECK |
| kind | build | validity / picture / threshold / unknown (classify unknown rows by reading them) |
| rule | build | the flag without labels, paths and numbers, so equal flags count together |
| item, figure | build | the full flag text; the matched figure (relative path) |
| queue | build | picture (inside the budget) / numbers (over the budget) / shared-cause (rule flags >= 50 % of >= 10 units; 3 examples stay in the picture queue) / threshold / resolved (flag gone since the last build) |
| verdict | reviewer | `ok`, `check` (a researcher must look) or `fail` (processing is wrong) |
| note | reviewer | starts with `[picture reviewed]` or `[picture not viewed]`, then one concrete line |
| suggested_decision | reviewer | `accept`, `rerun`, `exclude`, or empty (the researcher decides) |
| evidence | reviewer | `;`-separated paths under `<modality>/` of every figure viewed |
A rebuild keeps what was filled in (matched on modality + target + rule). `check` requires a verdict and a prefixed
note on every FAIL / picture / unknown row that is not resolved, existing evidence files, at most `--cap` viewed
pictures, and a reason for every row of `left_out.tsv`. Exit code 1 when anything is incomplete.

## Decision records

Keep researcher decisions append-only (one record per decision: unit label, modality, decision, note, evidence,
who, when). A run decision uses the run label and must never be recorded on the visit label (that would cover every
run of the visit). A decision on a visit that is already left out replaces the automatic reason.
