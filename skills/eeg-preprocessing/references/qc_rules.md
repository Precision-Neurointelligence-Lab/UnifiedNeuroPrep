# EEG QC rules and left-out records

Nothing is excluded automatically: every flag is listed with its evidence, a researcher decides. FAIL rules are the
method's rejection gates; CHECK rules are review triggers, first settings to recalibrate on the first large dataset
(look at the distribution of each metric and record the change).

## Status per condition

| Status | Rule |
| --- | --- |
| FAIL | no usable result: rejected by a gate (> 30 % bad channels, > 90 % components removed), failed, or missing |
| SKIPPED | below the minimum usable duration (60 s) or without a usable block: a rule, nothing to rerun; record the measured seconds |
| CHECK | `bad_channels` > 20 % interpolated; `ics_removed` > 60 % of the fitted components; `short_retained` < 75 % of the marked block time kept as source epochs; `prep_fallback` PyPREP failed; `no_montage` no electrode positions; `alpha_ec_lt_eo` posterior alpha (occipital channels) eyes closed not above eyes open (only when both exist); `source_scale` log10 SD of the ROI time series beyond robust z 3.5 within the dataset (>= 10 conditions); `warnings` recorded by the method |
| PASS | no flag |

`source_scale` catches a wrong inverse, for example the float32-resume error (z about -9). Use only conditions with
status success for QC numbers.

## Review

1. Counts per flag first; a flag on most conditions points to a misfiring rule or a wrong setting (montage, labels,
   line frequency), not bad data.
2. Picture-type flags (bad channels, components, alpha) are judged from the spectra, channel and component figures;
   view a few dozen figures at most, outliers first.
3. Record each verdict with how it was reached (`[picture reviewed]` / `[picture not viewed] ok by numbers`).
4. Report retained duration per condition; do not compare features from unequal or too-short segments without review.
5. An automatic delivery limit (for example at most 2.5 % FAIL) counts FAIL only, never SKIPPED.

## Left-out records

Every recording unit WITH EEG that is not in the deliverable gets a row with its reason; units without any EEG get
none.

| Category | Status | Meaning |
| --- | --- | --- |
| `no_configured_task` | SKIPPED | only EEG of tasks the run does not read |
| `no_readable_eeg_file` | SKIPPED / FAIL | no supported format, or data parts (.eeg, .vmrk, .fdt) without their header |
| `no_usable_condition` | SKIPPED | every condition below the minimum duration |
| `condition_too_short` | SKIPPED | one condition only; the others are processed |
| `preflight_error` | FAIL | unreadable or truncated file, missing events or channels, no line frequency, refused condition intervals |
| `excluded` | FAIL | held back by a person; the reason is the evidence |
| `not_processed` | FAIL | no output: not finished, not selected yet, failed before a result, or raw file gone |
| `failed_<decision>` | FAIL | the task failed and is not retried automatically |
