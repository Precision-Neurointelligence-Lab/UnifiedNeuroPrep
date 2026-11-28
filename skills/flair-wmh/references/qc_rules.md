# FLAIR / WMH QC rules and left-out records

None of these triggers is an exclusion rule. They select what a person looks at; the researcher decides.

## Triggers

| Level | Trigger |
| --- | --- |
| FAIL | missing or unreadable image; implausible FLAIR -> T1w or T1w -> MNI affine; folding warp voxels; missing or unreadable BIANCA mask (regional stage) |
| CHECK | empty WMH mask; WMH > 200 ml; T1w -> MNI brain Dice < 0.80; > 1 % extreme-Jacobian voxels; study robust outliers (\|robust z\| > 3.5, at least 10 visits) of Dice and extreme-Jacobian share; total WMH \|z\| > 3 within the study; > 5 % of the WMH outside the MNI lobar atlas |
| information | share of the WMH removed by the BIANCA mask (depends on lesion location; a study that reports BIANCA-masked outcomes sets its own threshold from its data) |
| note | 2D FLAIR; low-resolution T1w; input chosen among several candidates |

## Review

1. Counts per trigger first; a trigger on most visits is a misfiring rule or input, not bad data.
2. Overlays (`wmh_overlay` three-plane figure) for every FAIL and segmentation CHECK: missed lesions, leakage into
   cortex, artefacts, FLAIR-T1w alignment. Registration snapshots for registration triggers. Name the failed layer:
   wmh / flair_t1 / mni / atlas.
3. A few dozen figures per dataset at most; long lists judged by numbers first (Dice, Jacobian, volume z).
4. Record each verdict with how it was reached (`[picture reviewed]` / `[picture not viewed] ok by numbers`).
5. Thresholds are first settings; calibrate against human ratings of registrations when available.

## Left-out records

Every visit WITH a FLAIR image that is not in the deliverable gets a row; visits without FLAIR get none.

| Category | When | Status |
| --- | --- | --- |
| `no_t1w_session` | FLAIR but no T1w in the visit | SKIPPED (nothing to rerun) |
| `excluded_session` | held back by a person; the reason is the evidence | NOT_DONE |
| `not_processed` | pre-flight ERROR, no usable image (the selection rule says why), or no finished outputs (which are missing, last job state) | NOT_DONE / FAIL |

A visit excluded after it was processed stays in the outputs and is marked; a manual note replaces the automatic
reason for the same visit.
