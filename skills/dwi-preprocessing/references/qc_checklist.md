# DWI QC checklist: pre-flight, automatic numbers, review

Principle: numbers for every session first, pictures for the flagged ones, a person decides exclusions. Nothing is
deleted; problems are recorded with their evidence and the analysis decides what to leave out.

## 1. Pre-flight (before submission; `scripts/check_dwi_inputs.py`)

ERROR visits are left out and listed; stop the whole dataset when more than about 20 % of the visits have an ERROR
(one shared cause is likely).

| Check | Level | Why |
| --- | --- | --- |
| unreadable header, truncated gzip | ERROR | broken files fail hours later |
| no orientation in the header (qform_code = sform_code = 0; DWI, T1w) | ERROR | every tool guesses the orientation: turned or mirrored head, b-vectors in the wrong frame. A valid but WRONG orientation passes: look at the images |
| `.bval` / `.bvec` missing, count != volumes, bvec not 3 rows | ERROR | wrong gradient table = wrong model |
| no b <= 50 volume | ERROR | no reference for registration, eddy and models |
| fewer than 7 volumes | ERROR | no fit possible |
| `PhaseEncodingDirection` missing | ERROR | eddy cannot run |
| no run-level JSON (only inherited) | ERROR | QSIPrep 1.1.1 stops in `gather_inputs` |
| neither `TotalReadoutTime` nor `EffectiveEchoSpacing` | ERROR (WARN if filled from documented `Estimated*` fields) | no default readout time |
| sidecar not valid JSON | ERROR | dropped silently by the tools |
| non-unit b-vectors | WARN | scaled or corrupted table |
| header voxel > 1.5 x slice thickness with extent > 250 mm | ERROR (WARN for head-sized extent; FOV > 350 mm WARN) | stretched head |
| no T1w / several T1w | ERROR / WARN | QSIPrep averages several; recon-all must get the same |
| several DWI runs; runs with different matrix or voxel size | INFO / WARN | QSIPrep concatenates them |
| field map names a missing DWI file; field maps name other DWI runs but not this one | ERROR | distortion correction silently skipped |
| field maps for BOLD only; `IntendedFor` naming a missing non-DWI file | INFO / WARN | no SDC for DWI by design / harmless |
| SDC source per run (field map linked by `IntendedFor`, reverse-PE DWI run, none; a `B0FieldIdentifier` / `B0FieldSource` link is not a source) | INFO | compared later with what QSIPrep did |
| linked EPI field maps (`*_epi`) that all have the DWI run's own `PhaseEncodingDirection`, no reverse-PE DWI run in the session (`fmap_same_pe_as_dwi`) | WARN | TOPUP / DRBUDDI need a reversed phase encoding: expect no SDC; the SDC source still names the field map, so the QC FAILs the run unless the field map is unlinked in the view (or the session is run with field-map-less SyN) and "no distortion correction" recorded. Never guess the polarity from `dir-` |
| a DWI run whose only link to a field map is `B0FieldSource` = the field map's `B0FieldIdentifier` (`dwi_b0field_only_link`) | WARN | QSIPrep 1.1.1 finds field maps by `IntendedFor` only (pybids `get_fieldmap`): no SDC although the data have a field map; the SDC source is none, so the QC expects none. Add `IntendedFor` (subject-relative path) in the view, or accept and record "no distortion correction" |
| per-site SDC plan (`sdc_plan`; `no_sdc_by_plan` per visit): usable source = an `IntendedFor` field map that is not same-PE only, or a reverse-PE DWI run; sites from a site column, else the DWI sidecars' scanner identity, else one site | WARN / INFO | `nosdc` visits run with `--ignore fieldmaps`; the QSIPrep report must say None and the QC expects none (a correction = FAIL; never "sources but no correction") |
| a `nosdc` visit whose source is a reverse-PE DWI run (`sdc_plan_reverse_pe`); a subject planned two ways (`sdc_plan_partial_subject`); a `nosdc` visit listed for SyN (`sdc_plan_syn_conflict`); new visits that would change the plan (`sdc_plan_changed`) | ERROR (route stops) | QSIPrep cannot run them as planned: keep SDC at the site (`sdc_keep_sites`, while no visit has started), exclude the visit, or delete the plan and rerun the affected visits |
| session listed for field-map-less SyN but has an SDC source; only some sessions of a subject listed | ERROR | `--force-syn` would replace the field map / applies to every session of the QSIPrep call |
| number of non-zero shells (MRtrix rules) | INFO | SS3T (1) or MSMT (>= 2); none = GQI only |
| derived maps / 2-volume trace series | WARN | leave out of the view |

## 2. Automatic QC after the run

| Stage | Numbers | FAIL | CHECK |
| --- | --- | --- | --- |
| QSIPrep | SDC done vs SDC source (SyN for listed sessions); raw diffusion contrast; report errors; T1w used vs T1w of the visit; `desc-image_qc.tsv`: mean / max FD, max relative translation, `t1_dice_distance`, dropout slices before / after eddy, neighbouring-volume correlation, CNR b0 / DWI, directions, max b | report lists errors; anatomy from another number of T1w; source present but no SDC; listed for SyN but no SDC reported; raw diffusion contrast mean(b > 500) / mean(b0) in the brain > 0.90 (no diffusion weighting; ~0.3-0.6 at b = 1000) | mean FD > 0.5 mm, max FD > 3 mm, Dice distance > 0.10, any dropout slice after eddy, SDC without a source (not for SyN sessions); SyN done (look at the picture) |
| FreeSurfer (HSVS) | recon-all finished; topology holes per hemisphere; vessel-label fix used; a FreeSurfer made elsewhere: input vs the session's T1w (grid, affine, voxel correlation), eTIV, Talairach scale | reused FreeSurfer not this session's T1w (correlation < 0.95, grid or affine > 1 mm differ) or eTIV outside 700-2200 mL / Talairach scale outside 0.75-1.35 | holes > 100 (look at the T1w) |
| MRtrix | `tckgen -act`; SIFT2 weight count; SIFT2 mu | no ACT; weights != streamlines | mu outlier |
| matrices | NaN only as whole rows / columns of uncovered nodes; atlas coverage of the brain mask; labels lost on the grid; nodes with < 10 % inside the mask; every atlas present, finite, symmetric, nonnegative | other NaN, Inf, asymmetric or negative SC, atlas missing | atlas < 85 % inside the mask; many nodes outside the field of view |
| dataset (>= 8 sessions) | robust z (median / MAD) of Dice distance, neighbouring-volume correlation, SC density | Dice distance > 0.20 | \|z\| > 3.5 in the bad direction AND beyond the floor (Dice distance > 0.07, neighbour corr < 0.90, MRtrix SC density < 0.70, DSI Studio SC density < 0.15) |

### First thresholds and the distribution they came from (50 single-shell young-adult scans)

| Metric | median | p95 | max | Rule |
| --- | --- | --- | --- | --- |
| mean FD (mm) | 0.21 | 0.37 | 0.49 | CHECK > 0.5 |
| max FD (mm) | 0.64 | 2.21 | 5.84 | CHECK > 3.0 |
| DWI-T1w Dice distance | 0.050 | 0.071 | 0.116 | CHECK > 0.10, FAIL > 0.20, outlier floor 0.07 |
| dropout slices before / after eddy | 0 / 0 | 1 / 0 | 7 / 0 | CHECK > 5 before, > 0 after |
| neighbouring-volume correlation | 0.955 | - | min 0.876 | outlier floor 0.90 |
| FreeSurfer holes per hemisphere | 19 | 46 | 63 | CHECK > 100 |
| atlas fraction inside the DWI mask | 0.896 | p5 0.866 | min 0.759 | CHECK < 0.85 |
| nodes outside the DWI field of view (13 atlases) | 12 | 45 | 113 | CHECK > 50 |
| SC density, MRtrix AAL116 | 0.896 | - | min 0.452 | outlier floor 0.70 |
| SC density, DSI Studio AAL116 | 0.276 | - | min 0.087 | outlier floor 0.15 |

What transfers: the FAIL rules check that outputs are complete and valid (missing steps, NaN between covered nodes, no
ACT, wrong SIFT2 count, failed registration, missing distortion correction) and hold everywhere. Number limits depend
on cohort and protocol (motion in aging or clinical cohorts, field of view, resolution, single- vs multi-shell,
streamline settings); the outlier rule (robust z > 3.5 AND beyond a lenient floor) adapts to each dataset. Fixed
young-cohort limits flag aging cohorts; pure relative outliers flag trivial values in tight cohorts; an outlier needs
both. If a number rule flags more than about 10 % of a dataset, look at the distribution before changing it.

## 3. Review order and picture budget

1. Numbers -> figures of FAIL and picture-type CHECK sessions (registration, coverage, holes, SDC) -> a person
   decides, writing every exclusion with reason, evidence and date. Motion and contrast thresholds are an analysis
   decision, not a picture question.
2. A FAIL / CHECK in most scans is almost always one rule or input table that misfired: find it from the flag counts,
   fix it, rerun the QC.
3. Look at a few dozen figures per dataset at most: outliers by number plus a few typical scans. Record each verdict
   as `[picture reviewed]` or `[picture not viewed] ok by numbers (...)`.
4. Motion in a large dataset: a stratified sample of about 20 motion-only CHECK scans (by mean and max FD). If
   registration, masks and coverage are fine there, view no more motion pictures; list from the numbers only scans
   with implausible values (displacement > 50 mm) and sustained high motion.
5. The figure per session: b0 reference with the T1w brain-mask outline, three planes (registration and field of view;
   for example a DWI that stops above the lowest cerebellum).

Not automated yet (check by hand when relevant): eddy outlier-replacement counts per volume (read before the work
folder is removed), FA / MD histogram outliers, SC test-retest within subject.

## 4. Left-out records

Every visit with a DWI series that is not in the deliverable gets a row with its reason: no T1w (skipped by rule),
excluded by a person (with the reason), pre-flight ERROR codes, last failed attempt per step, left out by the working
view, or one step excluded (for example MRtrix only).
