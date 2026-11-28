# What the QC flags usually mean, and how to settle them

Collected while reviewing several thousand visits of public and clinical datasets (young, aging, clinical and
child cohorts). Use it to write a verdict, and name the row you follow (or write "no earlier case"). A new pattern
becomes a new row here (or a new lesson in the shared lesson collection) once it is understood.

Kinds: **validity** = an output is missing, broken or impossible (always reviewed, never relaxed); **picture** = a
figure settles it; **threshold** = a number the researcher decides on at analysis time (no picture review, counts
only).

## Severity and who looks

| Severity | Meaning | Who |
| --- | --- | --- |
| FAIL | processing is wrong or incomplete: missing output, failed run record, no distortion correction although field maps are linked, report errors, unfinished FreeSurfer, clearly wrong skull-strip or registration, invalid arrays | agent reads numbers, logs and (if needed) the figure; researcher decides |
| CHECK, picture | alignment, mask, normalization, segmentation, topology, field-map, artifact-component flags | agent judges from numbers first, a figure only for outliers |
| CHECK, threshold | motion, tSNR, eTIV, short data, no-signal regions | nobody views pictures; summarized by counts |
| OK | nothing | - |

## Dataset-wide flags (one rule flags most units)

Almost always one rule or input table that misfired, not bad data. Find it from the numbers, fix it, rerun
the automatic QC, and review only what is left.

| Pattern | Shared cause found | Fix |
| --- | --- | --- |
| BOLD/T1w mask Dice low in (almost) every run, alignment fine | the BOLD brain mask includes the scalp throughout the dataset (coverage of the anatomical mask >= 0.97, mask > 1.15 x its size) | the automatic QC reports `oversized_bold_mask` instead of a Dice flag; older summaries: rerun the QC |
| almost every visit FAIL with the same flag right after an ID or naming change | IDs differ on the two sides of a merge (a kept suffix, a space entity) | compare IDs without suffixes; rebuild |
| field-map misalignment FAIL in (almost) every run of one site or protocol, pictures aligned | that site used another field-map method (GRE phase-difference / B0 map vs PEPOLAR); the edge-score level depends on the method (PEPOLAR medians about 0.5-0.8, GRE about 0.3-0.4) | the automatic QC judges each run against the runs with the same method when there are at least 50 (`reference` in `sdc_alignment_qc`); a smaller group is judged against the study: compare its scores among themselves and with the pictures before blaming the data |
| field-map misalignment FAIL in many aligned runs | the study's edge-score median is very low (GRE magnitude references, about 0.1): the score cannot separate aligned from misaligned runs | below a median of about 0.2 the picture decides; FAIL becomes CHECK |
| many "output missing" FAILs in one QC run, files present now | the QC ran during a file-system incident and read nothing | rerun the QC for those units; not a data problem |
| Jacobian / Dice outliers in a third of an aging cohort | fixed young-cohort limits | outlier = dataset robust z beyond 3.5 AND beyond an anatomical floor |
| trivial outliers in a very tight young cohort | pure dataset-relative rule | same: both conditions |
| motion CHECK rates differ between protocols of one dataset | FD depends on TR (short-TR runs show respiration pseudo-motion) | compare motion within one TR only |

## sMRI / anatomy (fMRIPrep + FreeSurfer)

| Flag | Usually means | Verdict pattern |
| --- | --- | --- |
| FreeSurfer/fMRIPrep brain-mask Dice or volume ratio low (ratio 0.80-0.87) | the template-based mask is tighter than FreeSurfer's; atrophy | mask follows the brain on the overlay -> `ok` |
| brain-mask Dice < 0.88 or ratio outside 0.75-1.3 | skull-strip failure (e.g. one mask 980 mL vs 1600 mL) | `fail` for sMRI of the visit; fMRI usually still usable (BOLD alignment is independent) |
| Jacobian maximum high (6-12) | large ventricles / atrophy, normal in aging | normalized image plausible -> `ok`; > 15 -> `check` (extreme ventriculomegaly, researcher decides) |
| nonpositive Jacobian / > 1 % extreme Jacobian | folding warp | `fail`, look at the normalized T1w |
| low template correlation, normal Dice | very large field of view (neck) or extreme ventricles | normalized image fine -> `ok` |
| low T1w median/upper-intensity ratio, many dark voxels | the T1w bias correction failed: preprocessed T1w nearly black with a hot spot, raw T1w normal; FreeSurfer, template fit and BOLD alignment stay correct | `check`: "preprocessed T1w intensities unreliable; FreeSurfer and fMRI usable" |
| same ratio low but picture normal | flat but correct contrast of some older protocols | judge the picture -> `ok` |
| large topology defect (tens of thousands of vertices) / very negative Euler number with a grainy, low-contrast T1w | low-SNR acquisition, often one scanner model | `check`: sMRI tables unreliable |
| same with a blurry, ringing T1w | motion-degraded T1w | `check`: sMRI unreliable |
| mask Dice and template Dice outliers together, holes in the template-space T1 | holes in FreeSurfer's `brain.mgz` | `check`: sMRI unreliable, FC usually fine |
| gray / white volume outlier, segmentation normal | a large or small brain | `ok` |
| "no raw T1w matched" / T1w count differs | a deliberate T1w selection, or a missing input | compare with the images the BIDS view selected before calling it missing |

Not computed by the automatic sMRI QC described in `SKILL.md` (check by hand when needed): Euler number per hemisphere and the largest
topology defect (`mris_euler_number`, `recon-all.log`), GM/WM contrast-to-noise.

## fMRI

| Flag | Usually means | Verdict pattern |
| --- | --- | --- |
| low BOLD/T1w edge correlation (numeric outlier) | the alignment score: edge correlation of the template-space BOLD reference with the visit's template-space T1w; aligned runs score far above misregistered ones (one study: median 0.43, the misregistered run 0.05) | outliers only: WM border follows the EPI -> `ok`; BOLD reference off the brain -> `fail`, rerun the visit with `--bold2anat-init header` reusing its FreeSurfer (not when T1w and BOLD do not share scanner coordinates, e.g. a converter re-centred the T1w) |
| BOLD/T1w mask Dice 0.70-0.88 | low EPI contrast or susceptibility dropout (inferior temporal, frontal, cerebellum) | reference aligned -> `ok`, note the dropout |
| BOLD/T1w mask Dice < 0.5 | broken acquisition: the reference is a blob, not a brain | `fail`; suggest excluding that run only |
| BOLD/T1w mask Dice 0.6-0.8 | severe motion wrecked the reference, or a cut field of view | read the run in the native report; often a motion-threshold case |
| SDC edge score low (FAIL / CHECK) | field map applied in the wrong place (misaligned field-map reference mask) or a degraded reference | red edges shifted / rotated against the field-map reference, double contours -> `fail`, rerun; edges on the brain outline despite the flag (blurry reference, unmasked background, partial slab, much finer field-map grid) -> `ok`. A large shift alone is head motion |
| linked field maps but no SDC applied | broken links, same phase-encoding direction for field map and BOLD (pre-flight WARN `fmap_same_pe_as_bold` reports it before submission), or several B0FieldIdentifiers of which one was paired | data defect; fix the metadata in a working view and rerun the visit |
| SDC applied without a matched raw source | metadata inherited from a dataset-level sidecar (B0FieldIdentifier / B0FieldSource), or one B0FieldIdentifier used in several sessions of the subject (sdcflows pools their images; the fieldmap JSON's `RawSources` lists images of other sessions) | inheritance: usually fine, confirm it; pooled sessions: data defect, give each session its own identifier and rerun (pre-flight ERROR `fmap_cross_session` blocks it before submission) |
| `sdc_ok` False (qc_summary.json, per run) | no SDC although field maps are linked to the run, or SDC applied and the SDC coregistration rule gives FAIL; True = applied without such a FAIL (a CHECK leaves True: the picture decides); empty = no linked field map and no SDC, or no SDC by decision (`sdc_plan` "nosdc": the per-site SDC plan ran the visit with `--ignore fieldmaps`) | read with the flags above; the fMRI `METHODS.md` "Distortion correction (SDC)" paragraph counts the visits without SDC by reason (by decision included) |
| visit without SDC by decision (`qc_summary.json` `sdc_plan.records`: `no_sdc_longitudinal` = subject rule, `no_sdc_site` = whole site chosen by a person) | the per-site SDC plan, decided before processing: one subject (or site) processed one way | not a defect: never `fail` it for missing SDC; SDC found in such a visit is (fMRI flag, DWI FAIL) |
| volumes / TR / slice timing differ from raw | wrong inputs or a reused output from another attempt | `fail`, rerun |
| uniform bright disc as BOLD reference, tSNR > 200 and mean FD < 0.05 mm | a QA phantom archived as a participant run | `check`, suggest excluding that run; the visit's other runs stay |
| mean FD > 0.5 mm, > 20 % frames above 0.5 mm | motion | threshold: counts only (see the motion sample in `SKILL.md`) |
| max FD > 50 mm with DVARS spikes | corrupt volumes, not head movement | record as "corrupt frames" from the numbers |
| mean FD > 0.8 mm and > 50 % frames above 0.5 mm | sustained high motion | record from the numbers; the analysis threshold decides |
| no-signal ROIs | regions outside the field of view or in dropout (NaN rows and columns) | threshold: counts per atlas; never a picture |

Not computed by the automatic fMRI QC described in `SKILL.md`: the BBR registration-fallback flag and its cost (read the native fMRIPrep
report / log), the aCompCor mask overlap with WM+CSF.

## DWI

| Flag | Usually means | Verdict pattern |
| --- | --- | --- |
| DWI/T1w Dice distance > 0.2 | registration failed | `fail` on the b0 + T1w outline figure; rerun |
| Dice distance 0.1-0.2 or a dataset outlier | partial field of view, dropout, motion | outline follows the brain -> `ok` |
| raw SDC source but no correction reported | broken field-map links | `fail`, fix the links, rerun |
| T1w count used differs from the visit | anatomy from other images | `fail` unless the selection was deliberate |
| dropout slices after correction | residual signal loss | look at the figure; usually `check` |
| max FD > 3 mm / mean FD > 0.5 mm | motion | threshold: counts only |
| nodes outside the DWI field of view (NaN rows/columns) | small field of view (e.g. lowest cerebellum not covered) | threshold: counts per atlas |
| low SC density outlier, ACT missing, wrong SIFT2 count | tracking problem | missing ACT / wrong count = `fail`; density outlier -> look at the figure |

## FLAIR / WMH

| Flag | Usually means | Verdict pattern |
| --- | --- | --- |
| missing / unreadable image or mask, implausible affine, folding warp, missing BIANCA mask | validity | `fail` |
| empty WMH mask | young or healthy participant, or a failed segmentation | look at the overlay: lesions visible but not segmented -> `fail` |
| WMH > 200 mL or volume |z| > 3 | large confluent lesions, or a segmentation leaking into cortex / artefacts | overlay decides |
| low T1w-template brain Dice, extreme Jacobian, registration outliers | registration problem or atrophy | overlay decides |
| > 5 % of WMH outside the atlas | lesions at the atlas edge, or misregistration | overlay decides |
| share removed by the BIANCA mask | depends on lesion location, not on failure | information only unless the study set its own threshold |
| 2D FLAIR (thick slices) or coarse T1w | the segmenter was trained on 3D FLAIR | keep with a review note |

## EEG

| Flag | Usually means | Verdict pattern |
| --- | --- | --- |
| rejected / failed condition | the original rejection gates or a crash | `fail`; read the reason |
| `bad_channels` > 20 % interpolated, `ics_removed` > 60 % | noisy recording or over-aggressive cleaning | look at the channel / component figures and spectra |
| `alpha_ec_lt_eo` | eyes-closed posterior alpha not above eyes open: swapped labels, drowsiness, or bad posterior channels | spectra decide; swapped labels = `fail` |
| `source_scale_outlier` | a wrong inverse solution (scale far from the dataset) | `fail` after checking the montage and forward model |
| `no_montage`, `prep_fallback`, `iclabel_warning` | missing electrode positions, bad-channel method fallback, classifier warning | figure and log decide |
| `short_retained`, `short_recording` | little usable time | threshold: counts only; unequal lengths are an analysis decision |
| SKIPPED (below the minimum duration) | rule-based, nothing to rerun | not a FAIL; recorded with the duration |

## Thresholds: when to recalibrate

- Validity rules hold for every dataset; never relax them to make a dataset pass. A FAIL is rerun, or the unit is
  left out with its reason.
- Number rules depend on cohort and acquisition. Recalibrate once on the first dataset of a new kind (aging,
  clinical, children, multiband / short TR, multi-shell DWI, partial field of view, new resolution) or when one rule
  flags more than about 10 % of a dataset (normal: 1-5 % picture-type CHECKs).
- How: per metric the median, 95th percentile and maximum; view the flagged units and a few just inside the limit;
  change a limit only when the pictures show the flagged units are normal (or missed ones bad); prefer "robust z
  beyond 3.5 AND beyond a floor" to moving a fixed limit; never change a limit for one unit. Record the change with
  date, n, distribution and old -> new value.
- Motion limits for analysis are not QC thresholds: the analysis chooses them from the delivered mean FD.
